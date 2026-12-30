"""Local project discovery and non-overwriting, validated backup/restore."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile
from . import local_workspace as ws, lifecycle as lc, revisions as rev
from .project_guard import exclusive, LOCK_NAME

MAX_BYTES = 200 * 1024 * 1024
MAX_FILES = 10000
ID = re.compile(r'[0-9a-f]{64}')


def projects(root):
    """Return saved project descriptions; corrupted projects remain visible."""
    result = []
    for p in sorted(Path(root).glob('*')):
        if not ID.fullmatch(p.name) or not p.is_dir() or p.is_symlink():
            continue
        try:
            conf, _ = ws.load_project(p)
            result.append((p, conf.name, None))
        except Exception as exc:
            result.append((p, 'Unreadable project', str(exc)))
    return result


def validate_project(project):
    conf, _ = ws.load_project(project)
    for attempt in ws.attempts(project, conf):
        ws.read_draft(conf, attempt)
    locked = ws.locked_attempt(project, conf)
    history = project / 'revisions'
    if history.exists() and any(history.iterdir()):
        if not locked:
            raise ValueError('Revision history has no initial lock')
        chain = rev.load_chain(conf, history)
        original = lc.read_snapshot(conf, locked, ws.initial_order(conf), 'locked', {})
        if any(chain[0].get(k, []) != original.get(k, []) for k in ('owners','requests','reservations','request_proof')):
            raise ValueError('Revision history differs from initial lock')
        active = rev.path_for(history, chain[-1]['revision'] + 1, 'draft')
        if active.exists():
            rev.verify_draft(conf, chain[-1], rev.read_json(active))
    return conf


def safe_name(name):
    p = PurePosixPath(name)
    if (not name or '\\' in name or ':' in name or '\x00' in name or p.is_absolute()
            or any(part in ('', '.', '..') for part in name.split('/'))):
        raise ValueError('Unsafe backup path')
    return p


@exclusive
# Back up the saved conference rather than the whole installation. This keeps the allocation
# history portable without including the Python environment.
def backup(project):
    project = Path(project)
    if project.is_symlink() or not ID.fullmatch(project.name):
        raise ValueError('Invalid project folder')
    validate_project(project)
    files = {}
    total = 0
    out = BytesIO()
    with ZipFile(out, 'w', ZIP_DEFLATED) as archive:
        for p in sorted(project.rglob('*')):
            if p.is_symlink():
                raise ValueError('Backup refuses symbolic links')
            if p.is_dir():
                continue
            if not p.is_file():
                raise ValueError('Backup refuses non-regular files')
            relative = p.relative_to(project).as_posix()
            safe_name(relative)
            if relative == LOCK_NAME:
                continue
            total += p.stat().st_size
            if total > MAX_BYTES or len(files) >= MAX_FILES:
                raise ValueError('Project exceeds backup size limit')
            data = p.read_bytes()
            files[relative] = sha256(data).hexdigest()
            archive.writestr('project/' + relative, data)
        archive.writestr('manifest.json', json.dumps({'version':1,'project_id':project.name,'files':files},sort_keys=True))
    return out.getvalue()


# A restored project must not overwrite an existing one. Also treat every path inside the ZIP as
# untrusted input.
def restore(root, data):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    if len(data) > MAX_BYTES + 2*1024*1024:
        raise ValueError('Backup too large')
    try:
        with ZipFile(BytesIO(data)) as archive:
            infos = archive.infolist()
            names = [i.filename for i in infos]
            if len(names) > MAX_FILES+1 or len(names) != len(set(names)) or sum(i.file_size for i in infos)>MAX_BYTES+2*1024*1024:
                raise ValueError('Backup exceeds limits or contains duplicate entries')
            for i in infos:
                safe_name(i.filename)
                if i.is_dir() or stat.S_ISLNK(i.external_attr >> 16):
                    raise ValueError('Backup contains unsupported entries')
            manifest = json.loads(archive.read('manifest.json'))
            pid, files = manifest['project_id'], manifest['files']
            if manifest['version'] != 1 or not isinstance(pid,str) or not ID.fullmatch(pid) or not isinstance(files,dict):
                raise ValueError('Unsupported backup manifest')
            if len(files) > MAX_FILES or set(names) != {'manifest.json'} | {'project/'+n for n in files}:
                raise ValueError('Backup manifest does not match files')
            if len({n.casefold() for n in files}) != len(files):
                raise ValueError('Backup has conflicting filenames')
            target = root / pid
            if target.exists() or target.is_symlink():
                raise ValueError('This conference already exists. Restore into a different installation; existing files were not changed.')
            with TemporaryDirectory(dir=root) as tmp:
                candidate = Path(tmp)/pid
                candidate.mkdir(mode=0o700)
                for name, digest in files.items():
                    relative = safe_name(name)
                    content = archive.read('project/'+name)
                    if sha256(content).hexdigest() != digest:
                        raise ValueError('Backup checksum mismatch')
                    p = candidate.joinpath(*relative.parts)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(content)
                validate_project(candidate)
                if target.exists() or target.is_symlink():
                    raise ValueError('Project already exists')
                candidate.rename(target)
            return target
    except (BadZipFile, KeyError, TypeError, OSError) as exc:
        raise ValueError(f'Invalid or damaged project backup: {exc}') from exc
