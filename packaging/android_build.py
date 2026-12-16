"""Adapt the pinned python-for-android bootstrap to the Android 17 SDK."""

import re
from pathlib import Path


def before_apk_build(toolchain):
    for arch in toolchain.ctx.archs:
        kivy = Path(f"_python_bundle__{arch.arch}", "_python_bundle", "site-packages", "kivy")
        if not (kivy / ".draw-without-gil").is_file():
            raise RuntimeError(
                f"The cached Android distribution for {arch.arch} lacks the Kivy drawing patch. "
                "Run 'buildozer android clean' and rebuild."
            )

    # Buildozer leaves project.properties intact in an existing distribution.
    # The bootstrap reads that file to generate both compileSdk and targetSdk.
    properties = Path("project.properties")
    remaining = [line for line in properties.read_text().splitlines()
                 if not line.startswith("target=")]
    properties.write_text("\n".join([f"target=android-{toolchain.ctx.android_api}", *remaining]) + "\n")
    Path("local.properties").write_text(f"sdk.dir={toolchain.ctx.sdk_dir}\n")


def before_apk_assemble(toolchain):
    manifest = Path("src/main/AndroidManifest.xml")
    # AGP 9 takes the SDK levels from build.gradle.
    content = re.sub(
        r'(?m)^    <uses-sdk android:minSdkVersion="\d+" android:targetSdkVersion="\d+" />\n',
        "",
        manifest.read_text(),
    )
    if "android:enableOnBackInvokedCallback=" not in content:
        content = content.replace("<application ", '<application android:enableOnBackInvokedCallback="true" ', 1)
    if "android:localeConfig=" not in content:
        content = content.replace("<application ", '<application android:localeConfig="@xml/app_locales" ', 1)
    manifest.write_text(content)
    locale_resource = Path("src/main/res/xml/app_locales.xml")
    locale_resource.parent.mkdir(parents=True, exist_ok=True)
    locale_resource.write_bytes(Path(__file__).with_name("app_locales.xml").read_bytes())
    build = Path("build.gradle")
    build.write_text(build.read_text().replace(
        "com.android.tools.build:gradle:8.11.0", "com.android.tools.build:gradle:9.2.1"
    ))
    wrapper = Path("gradle/wrapper/gradle-wrapper.properties")
    wrapper.write_text(wrapper.read_text().replace(
        "gradle-8.14.3-all.zip", "gradle-9.4.1-bin.zip"
    ))
