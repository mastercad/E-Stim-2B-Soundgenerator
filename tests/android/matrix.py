"""List the Android images used by CI, including minor and 16 KiB releases."""

import configparser
import json
from pathlib import Path

spec = configparser.ConfigParser(interpolation=None)
spec.read(Path(__file__).resolve().parents[2] / "buildozer.spec")
minimum = spec.getint("app", "android.minapi")
target = spec.getint("app", "android.api")
if not 24 <= minimum <= target <= 37:
    raise SystemExit("Review the available Android images for the new SDK range.")

images = [
    dict(api=api, image="37.0" if api == 37 else str(api),
         target="google_apis", arch="x86" if api == 27 else "x86_64")
    for api in range(minimum, target + 1)
]
if minimum <= 36 <= target:
    images.append(dict(api=36, image="36.1", target="google_apis", arch="x86_64"))
if target == 37:
    images.extend(dict(api=37, image=image, target="google_apis_ps16k", arch="x86_64")
                  for image in ("37.1", "37.2"))

print(json.dumps({"include": images}))
