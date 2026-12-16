"""Use the upstream Kivy recipe with the Android OpenGL concurrency patch."""

from pathlib import Path
from runpy import run_path

from pythonforandroid import recipe as p4a_recipe


_UPSTREAM_DIR = Path(p4a_recipe.__file__).with_name("recipes") / "kivy"
_UpstreamRecipe = run_path(str(_UPSTREAM_DIR / "__init__.py"))["KivyRecipe"]


class KivyRecipe(_UpstreamRecipe):
    def get_dir_name(self):
        return super().get_dir_name() + "-draw-without-gil"

    def apply_patch(self, filename, arch, build_dir=None):
        if filename != "draw-without-gil.patch":
            filename = str(_UPSTREAM_DIR / filename)
        super().apply_patch(filename, arch, build_dir)

    def _installed_patch_marker(self, arch):
        return Path(self.ctx.get_python_install_dir(arch.arch), "kivy", ".draw-without-gil")

    def should_build(self, arch):
        return super().should_build(arch) or not self._installed_patch_marker(arch).is_file()

    def build_arch(self, arch):
        super().build_arch(arch)
        self._installed_patch_marker(arch).touch()


recipe = KivyRecipe()
recipe.patches = [*_UpstreamRecipe.patches, "draw-without-gil.patch"]
