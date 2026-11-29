"""Forward the tested release to dependent jobs, including manual tag overrides."""
import os
from pathlib import Path
import re

tag = (os.environ.get('DEPLOYED_TAG') or os.environ.get('IMAGE_TAG')
       or os.environ.get('CI_COMMIT_TAG') or os.environ['CI_COMMIT_SHORT_SHA'])
color = os.environ.get('DEPLOYED_COLOR') or os.environ.get('DEPLOY_COLOR', 'blue')
if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}', tag) or color not in ('blue', 'green'):
    raise ValueError('Invalid release metadata')
Path('.ci-out').mkdir(exist_ok=True)
Path('.ci-out/release.env').write_text(f'DEPLOYED_TAG={tag}\nDEPLOYED_COLOR={color}\n')
