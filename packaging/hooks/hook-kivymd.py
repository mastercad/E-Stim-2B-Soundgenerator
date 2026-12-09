"""Bundle KivyMD resources and modules referenced by KV rules."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, get_package_paths


datas = collect_data_files("kivymd")

# Importing KivyMD UI packages during analysis can open a window on the builder.
package_dir = Path(get_package_paths("kivymd")[1])
hiddenimports = []
for source in package_dir.rglob("*.py"):
    module = source.relative_to(package_dir).with_suffix("").parts
    if module[0] == "tools":
        continue
    if module[-1] == "__init__":
        module = module[:-1]
    hiddenimports.append(".".join(("kivymd", *module)))
