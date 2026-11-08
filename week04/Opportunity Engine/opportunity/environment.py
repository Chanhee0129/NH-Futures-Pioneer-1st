"""국내 모의 인증 설정을 파일 또는 프로세스 환경 중 한 곳에서만 읽는다."""
from __future__ import annotations

import os
from pathlib import Path
import re


AUTH_FIELDS = ("NH_ENV", "NH_APP_KEY", "NH_APP_SECRET", "NH_ACCESS_TOKEN")
_FIELD_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _line_error(line_number: int, field: str | None = None) -> ValueError:
    # 알 수 없는 필드명도 인증값일 수 있으므로 허용한 이름만 오류에 포함한다.
    suffix = f" ({field})" if field in AUTH_FIELDS else ""
    return ValueError(f"환경 파일 {line_number}행{suffix}: 형식이 올바르지 않습니다.")


def parse_environment(text: str) -> dict[str, str]:
    """BOM·빈 줄·주석·따옴표를 지원한다. 실행·치환·이스케이프 해석은 하지 않는다."""
    result = {}
    for line_number, original in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = original.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise _line_error(line_number)
        field, value = line.split("=", 1)
        field, value = field.strip(), value.strip()
        if not _FIELD_NAME.fullmatch(field):
            raise _line_error(line_number)
        if value.startswith(("'", '"')):
            quote = value[0]
            closing = value.find(quote, 1)
            if closing < 0:
                raise _line_error(line_number, field)
            trailing = value[closing + 1:].strip()
            if trailing and not trailing.startswith("#"):
                raise _line_error(line_number, field)
            value = value[1:closing]
        else:
            # 값 내부의 #은 유지하고 공백 뒤 #만 인라인 주석으로 취급한다.
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
            if value.startswith("#"):
                value = ""
        if field in AUTH_FIELDS:
            if field in result:
                raise _line_error(line_number, field)
            result[field] = value
    return result


def load_live_environment(default_path: str | Path, *, env_file: str | Path | None = None,
                          environ=None) -> dict[str, str]:
    """기본 파일 부재 때만 프로세스 환경으로 대체한다. 두 출처를 합치지 않는다."""
    selected = Path(default_path if env_file is None else env_file)
    try:
        raw = selected.read_bytes()
    except FileNotFoundError:
        if env_file is not None:
            raise ValueError("지정한 환경 파일을 찾을 수 없습니다.") from None
        process = os.environ if environ is None else environ
        result = {field: process[field] for field in AUTH_FIELDS if field in process}
    except OSError:
        raise ValueError("환경 파일을 읽을 수 없습니다.") from None
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError as exc:
            line_number = raw[:exc.start].count(b"\n") + 1
            raise ValueError(f"환경 파일 {line_number}행: UTF-8 형식이 필요합니다.") from None
        result = parse_environment(text)
    mode = str(result.get("NH_ENV", "DEMO")).strip().upper()
    if mode != "DEMO":
        raise ValueError("NH_ENV: 국내 모의 환경 DEMO만 사용할 수 있습니다.")
    if "NH_ENV" in result:
        result["NH_ENV"] = mode
    return result
