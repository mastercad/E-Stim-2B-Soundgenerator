"""Use the upstream Python recipe with the CPython Android mimalloc fix."""

from pathlib import Path
from runpy import run_path

from pythonforandroid import recipe as p4a_recipe


_UPSTREAM_DIR = Path(p4a_recipe.__file__).with_name("recipes") / "python3"
_UpstreamRecipe = run_path(str(_UPSTREAM_DIR / "__init__.py"))["Python3Recipe"]


class Python3Recipe(_UpstreamRecipe):
    def apply_patch(self, filename, arch, build_dir=None):
        if filename != "android-mimalloc.patch":
            filename = str(_UPSTREAM_DIR / filename)
        super().apply_patch(filename, arch, build_dir)

    def _mimalloc_source(self, arch):
        return Path(self.get_build_dir(arch.arch), "Objects/mimalloc/prim/unix/prim.c")

    def prebuild_arch(self, arch):
        super().prebuild_arch(arch)
        # Patch cached source trees too. p4a skips its regular patch list there.
        if "defined(SYS_access) && !defined(__ANDROID__)" not in self._mimalloc_source(arch).read_text():
            self.apply_patch("android-mimalloc.patch", arch)

    def should_build(self, arch):
        if super().should_build(arch):
            return True
        library = Path(self.link_root(arch.arch), self._libpython)
        return self._mimalloc_source(arch).stat().st_mtime_ns > library.stat().st_mtime_ns


recipe = Python3Recipe()
