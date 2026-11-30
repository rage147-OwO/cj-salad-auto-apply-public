"""Store configuration; no live store is selected by default."""
import os
import re

STORE_ID = os.environ.get("SALAD_STORE_ID", "").strip()
STORE_NAME = os.environ.get("SALAD_STORE_NAME", "").strip()


def require_store_config():
    if not re.fullmatch(r"[1-9][0-9]{0,11}", STORE_ID) or not STORE_NAME:
        raise ValueError("SALAD_STORE_ID와 SALAD_STORE_NAME에 이용 권한이 있는 식당을 설정해 주세요.")
