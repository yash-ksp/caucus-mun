"""Reproducible, rank-blind permutation of available position identifiers."""
from hashlib import sha256
import json

DEFAULT_POSITION_SEED = 2027


# Do not always give the first school the first character on the list. A seed means the same
# inputs can be reproduced without using list order as a ranking of importance.
def shuffled_position_ids(ids, committee, *, seed=DEFAULT_POSITION_SEED):
    """Order IDs by seeded hash, independent of their original listing order.

    This is a deterministic pseudorandom permutation, not a significance score.
    The hash also gives surviving free IDs a consistent relative order.
    """
    def key(pid):
        payload = json.dumps([seed, committee, pid], ensure_ascii=False,
                             separators=(',', ':')).encode('utf-8')
        return sha256(payload).digest(), pid
    return sorted(ids, key=key)
