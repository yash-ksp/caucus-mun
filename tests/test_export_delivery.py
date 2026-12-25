from io import BytesIO
from zipfile import ZipFile
import pytest
from allocator.export_delivery import save_package, render_export


def package():
    out=BytesIO()
    with ZipFile(out,'w') as z:
        z.writestr('Administrator/Master Assignments.xlsx',b'master')
    return out.getvalue()


def test_save_no_overwrite(tmp_path):
    data=package()
    a=save_package(tmp_path,'initial_assignments.zip',data)
    b=save_package(tmp_path,'initial_assignments.zip',data)
    assert a!=b and a.parent==tmp_path/'exports'
    assert a.read_bytes()==b.read_bytes()==data


@pytest.mark.parametrize('name',['../out.zip','a/b.zip','bad.xlsx'])
def test_bad_name(tmp_path,name):
    with pytest.raises(ValueError): save_package(tmp_path,name,package())
    assert not (tmp_path/'exports').exists()


def test_bad_zip(tmp_path):
    with pytest.raises(ValueError): save_package(tmp_path,'export.zip',b'not zip')
    assert not (tmp_path/'exports').exists()


class UI:
    def __init__(self): self.downloads=[]; self.errors=[]
    def download_button(self,label,**kwargs): self.downloads.append(kwargs)
    def button(self,*a,**k): return True
    def error(self,s): self.errors.append(s)
    def caption(self,*a): pass
    def success(self,*a): pass
    def code(self,*a,**k): pass


def test_render_both_and_local(tmp_path):
    ui=UI()
    data=package()
    render_export(ui,tmp_path,b'master',lambda: data,filename='export.zip',master_filename='master.xlsx',key='test')
    assert len(ui.downloads)==2 and not ui.errors
    assert all(d['on_click']=='ignore' for d in ui.downloads)
    assert next((tmp_path/'exports').glob('*.zip')).read_bytes()==data


def test_master_available_when_bundle_fails(tmp_path):
    ui=UI()
    def fail(): raise ValueError('example failure')
    render_export(ui,tmp_path,b'master',fail,filename='export.zip',master_filename='master.xlsx',key='test')
    assert len(ui.downloads)==1 and ui.downloads[0]['data']==b'master' and 'example failure' in ui.errors[0]
