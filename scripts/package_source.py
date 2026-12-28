"""Build a source-only archive under the canonical project root."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root=Path(__file__).resolve().parents[1]
destination=root/'evaluation-platform-source.zip'
excluded={'.venv','node_modules','__pycache__','.pytest_cache','.git','work','.local'}
runtime_roots={'data','backups','instances'}
with ZipFile(destination,'w',ZIP_DEFLATED) as archive:
    for path in root.rglob('*'):
        relative=path.relative_to(root)
        if not path.is_file() or excluded.intersection(relative.parts) or relative.parts[0] in runtime_roots: continue
        if path.name=='.integrity-key':continue
        if path.name=='.env' or path.name.startswith('.env.'): continue
        if path.suffix=='.zip' or '.db' in path.name or path.name.endswith('.lock') and path.name!='package-lock.json': continue
        archive.write(path,Path('evaluation-platform')/path.relative_to(root))
print(destination)
