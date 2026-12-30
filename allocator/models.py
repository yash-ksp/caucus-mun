"""Typed input models for the conference allocator (Pydantic v2)."""
from datetime import date, datetime
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator

Category = Literal['Crisis', 'GA', 'Spec/JCC']
Status = Literal['Confirmed', 'Pending', 'Cancelled']
CATEGORIES = ('Crisis', 'GA', 'Spec/JCC')

# Deliberate local-app safety limit; avoid enormous inventories or solver domains.
MAX_PEOPLE_PER_RECORD = 10_000


class InputModel(BaseModel):
    @field_validator('*', mode='before')
    @classmethod
    def strip_strings(cls, value):
        if isinstance(value, bool):
            raise ValueError('Use a number or text, not TRUE/FALSE')
        return value.strip() if isinstance(value, str) else value


# The capacity column is in people. The positions property converts this to
# countries/characters, which are what actually get assigned.
class Committee(InputModel):
    name: str = Field(alias='Committee name', min_length=1)
    category: Category = Field(alias='Category')
    capacity: int = Field(alias='Capacity (people)', gt=0, le=MAX_PEOPLE_PER_RECORD)
    delegates_per_position: int = Field(alias='Delegates per position', ge=1, le=2)
    jcc_group: str | None = Field(default=None, alias='JCC group (if any)')
    max_positions_per_school: int = Field(alias='Max positions per school', gt=0)
    position_names: str | None = Field(default=None, alias='Position names (optional; semicolon separated)')

    @property
    def positions(self):
        return self.capacity // self.delegates_per_position

    @model_validator(mode='after')
    def check_capacity(self):
        if self.capacity % self.delegates_per_position:
            raise ValueError('Capacity must be divisible by delegates per position')
        if self.max_positions_per_school > self.positions:
            raise ValueError('School limit exceeds available positions')
        if self.position_names:
            names = [n.strip() for n in self.position_names.split(';')]
            if len(names) != self.positions or not all(names) or len(set(n.casefold() for n in names)) != len(names):
                raise ValueError('Provide exactly one unique name per position, or leave blank')
        return self


# No student names here. We only need the school, the seats they are asking for, and preferences
# the advisor supplies.
class Registration(InputModel):
    school: str = Field(alias='School name', min_length=1)
    timestamp: datetime = Field(alias='Registration timestamp')
    status: Status = Field(alias='Status')
    total: int = Field(alias='Total delegates', gt=0, le=MAX_PEOPLE_PER_RECORD)
    crisis: int = Field(alias='Crisis requested', ge=0, le=MAX_PEOPLE_PER_RECORD)
    ga: int = Field(alias='GA requested', ge=0, le=MAX_PEOPLE_PER_RECORD)
    spec: int = Field(alias='Spec/JCC requested', ge=0, le=MAX_PEOPLE_PER_RECORD)
    crisis_rankings: str | None = Field(default=None, alias='Crisis rankings (best first)')
    ga_rankings: str | None = Field(default=None, alias='GA rankings (best first)')
    spec_rankings: str | None = Field(default=None, alias='Spec/JCC rankings (best first)')
    comments: str | None = Field(default=None, alias='Comments / concerns')
    admin_notes: str | None = Field(default=None, alias='Admin notes')

    @field_validator('timestamp')
    @classmethod
    def local_wall_time(cls, value):
        if value.tzinfo is not None:
            raise ValueError('Use local conference time without a timezone offset')
        return value

    @property
    def quotas(self):
        return dict(zip(CATEGORIES, (self.crisis, self.ga, self.spec)))

    @property
    def rankings(self):
        return {cat: [n.strip() for n in (raw or '').split(',') if n.strip()]
                for cat, raw in zip(CATEGORIES, (self.crisis_rankings, self.ga_rankings, self.spec_rankings))}

    @model_validator(mode='after')
    def check_total(self):
        if sum(self.quotas.values()) != self.total:
            raise ValueError('Category requests must sum to total delegates')
        return self


class RegistrationPhase(InputModel):
    name: str = Field(alias='Registration type', min_length=1)
    start: date = Field(alias='Starts (inclusive)')
    end: date = Field(alias='Ends (inclusive)')
    priority: int = Field(alias='Priority (1 = highest)', gt=0)
    round_name: str = Field(alias='Allocation round', min_length=1)

    @model_validator(mode='after')
    def check_dates(self):
        if self.end < self.start:
            raise ValueError('Registration phase ends before it starts')
        return self


class AllocationRound(InputModel):
    name: str = Field(alias='Round name', min_length=1)
    order: int = Field(alias='Run order', gt=0)
    planned_date: date = Field(alias='Planned allocation date')
    lock_on_release: Literal['Yes', 'No'] = Field(alias='Lock on release?')


# Keep amendments separate from the original registration. This is especially important once
# advisors have received their positions.
class Change(InputModel):
    timestamp: datetime = Field(alias='Request timestamp')
    school: str = Field(alias='School name', min_length=1)
    kind: Literal['Add delegates', 'Remove delegates', 'Withdraw school'] = Field(alias='Change type')
    crisis: int | None = Field(default=None, alias='Crisis people', ge=0, le=MAX_PEOPLE_PER_RECORD)
    ga: int | None = Field(default=None, alias='GA people', ge=0, le=MAX_PEOPLE_PER_RECORD)
    spec: int | None = Field(default=None, alias='Spec/JCC people', ge=0, le=MAX_PEOPLE_PER_RECORD)
    surrendered: str | None = Field(default=None, alias='Positions surrendered (after release)')
    comments: str | None = Field(default=None, alias='Comments / concerns')
    status: Status = Field(alias='Status')

    @field_validator('timestamp')
    @classmethod
    def local_wall_time(cls, value):
        if value.tzinfo is not None:
            raise ValueError('Use local conference time without a timezone offset')
        return value

    @model_validator(mode='after')
    def check_quantity(self):
        counts = sum(n or 0 for n in (self.crisis, self.ga, self.spec))
        if self.kind == 'Withdraw school' and counts:
            raise ValueError('Full withdrawals must not specify partial quantities')
        if self.kind != 'Withdraw school' and counts <= 0:
            raise ValueError('Add/remove requests must specify a positive number of people')
        return self


class Conference(InputModel):
    name: str = Field(min_length=1)
    timezone: str = Field(min_length=1)
    committees: list[Committee]
    registrations: list[Registration]
    phases: list[RegistrationPhase]
    rounds: list[AllocationRound]
    changes: list[Change]
    rules: dict[str, str]
