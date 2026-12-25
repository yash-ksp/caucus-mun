from io import BytesIO
from pathlib import Path
from zipfile import ZipFile
import json
import pytest
from allocator import project_backup as pb, local_workspace as ws, lifecycle as lc

SAMPLE=Path(__file__).resolve().parents[1]/'data/sample/Conference_Allocator_Input.xlsm'

@pytest.fixture
def project(tmp_path):
    p,_,_=ws.import_workbook(tmp_path/'source',SAMPLE.name,SAMPLE.read_bytes())
    return p


def rewrite(data, change):
    with ZipFile(BytesIO(data)) as z:
        files={n:z.read(n) for n in z.namelist()}
    change(files)
    out=BytesIO()
    with ZipFile(out,'w') as z:
        for n,b in files.items(): z.writestr(n,b)
    return out.getvalue()


def test_list_and_round_trip(project,tmp_path):
    (project/'exports').mkdir(); (project/'exports'/'example.zip').write_bytes(b'saved export')
    assert pb.projects(project.parent)[0][:2]==(project,'Sample MUN Conference')
    target=pb.restore(tmp_path/'target',pb.backup(project))
    assert target.name==project.name
    assert (target/'input.xlsm').read_bytes()==SAMPLE.read_bytes()
    assert (target/'exports'/'example.zip').read_bytes()==b'saved export'
    with pytest.raises(ValueError,match='already exists'): pb.restore(tmp_path/'target',pb.backup(project))


def test_checksum(project,tmp_path):
    data=rewrite(pb.backup(project),lambda d:d.update({'project/input.xlsm':b'bad'}))
    with pytest.raises(ValueError,match='checksum'): pb.restore(tmp_path/'target',data)
    assert not list((tmp_path/'target').iterdir())


@pytest.mark.parametrize('name',['../escape','project/../../escape','/absolute','project/C:/escape','project/..\\escape'])
def test_path_traversal(project,tmp_path,name):
    data=rewrite(pb.backup(project),lambda d:d.update({name:b'x'}))
    with pytest.raises(ValueError,match='Unsafe'): pb.restore(tmp_path/'target',data)
    assert not list((tmp_path/'target').iterdir())


def test_corrupt_project(project):
    (project/'input.xlsm').write_bytes(b'corrupt')
    assert pb.projects(project.parent)[0][2]
    with pytest.raises(ValueError): pb.backup(project)


def test_reject_symlink(project,tmp_path):
    (project/'link').symlink_to(SAMPLE)
    with pytest.raises(ValueError,match='symbolic'): pb.backup(project)


def test_invalid_zip(tmp_path):
    with pytest.raises(ValueError,match='damaged'): pb.restore(tmp_path,b'not zip')


def test_restore_locked_revision(project,tmp_path,monkeypatch):
    from allocator import quality, revisions, local_revisions
    conf,_=ws.load_project(project)
    # A genuine solver-produced history, when OR-Tools is installed.
    pytest.importorskip('ortools')
    result,path=ws.generate(project,conf,ws.proposals(conf),time_limit=30)
    assert path is not None
    ws.approve(project,conf,path)
    local_revisions.history_directory(project,conf)
    target=pb.restore(tmp_path/'target',pb.backup(project))
    assert ws.locked_attempt(target,conf) is not None
    assert len(revisions.load_chain(conf,target/'revisions'))==1
