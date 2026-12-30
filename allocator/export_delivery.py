"""Deliver an already validated assignment package without recalculating it."""
from io import BytesIO
from pathlib import Path
from tempfile import mkstemp
from zipfile import ZipFile, BadZipFile
import os
import re
from .project_guard import exclusive


@exclusive
# Keep the local-save option in case the browser download fails. It should produce the same
# package, not run allocation again.
def save_package(project, filename, data):
    """Save privately within the project, never replacing an existing export."""
    if not re.fullmatch(r'[A-Za-z0-9_-]+\.zip', filename):
        raise ValueError('Invalid export filename.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if archive.testzip() is not None or 'Administrator/Master Assignments.xlsx' not in archive.namelist():
                raise ValueError('Assignment package is incomplete or damaged.')
    except BadZipFile as exc:
        raise ValueError('Assignment package is not a valid ZIP file.') from exc
    folder = Path(project) / 'exports'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = mkstemp(prefix=Path(filename).stem+'-', suffix='.zip', dir=folder)
    path = Path(name)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path.resolve()


def render_export(st, project, master, builder, *, filename, master_filename, key, label='Download all assignments (.zip)', master_label='Download master workbook only (.xlsx)'):
    # Master download remains available even if package generation fails.
    try:
        data = builder()
    except Exception as exc:
        st.error(f'Could not create combined assignment ZIP: {exc}')
    else:
        st.download_button(label, data=data, file_name=filename,
                           mime='application/zip', key=key+'-bundle', on_click='ignore')
        if st.button('Save ZIP to project folder instead', key=key+'-save-local'):
            try:
                path = save_package(project, filename, data)
                st.success('ZIP saved on this computer.')
                st.code(str(path), language=None)
                st.caption('On Mac, open Finder, press Command + Shift + G, and paste the folder path below.')
                st.code(str(path.parent), language=None)
            except Exception as exc:
                st.error(f'Could not save ZIP locally: {exc}')
        st.caption('Administrator only: distribute individual recipient files, not the entire ZIP. Drafts are marked unapproved.')
    st.download_button(master_label, data=master, file_name=master_filename,
                       mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                       key=key+'-master', on_click='ignore')
