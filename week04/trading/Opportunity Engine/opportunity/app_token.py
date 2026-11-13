"""앱의 국내 모의 토큰을 복사·재발급 없이 읽는 인증 입력."""
from datetime import datetime, timedelta
import json
from pathlib import Path

from .models import KST
from .nh_websocket import DemoSessionProvider


class AppTokenError(ValueError):
    """인증값이나 파일 본문을 포함하지 않는 고정 안내만 사용한다."""


def _read(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(1_048_577)
        if len(raw) > 1_048_576:
            raise AppTokenError("앱 인증 파일의 크기가 제한을 초과했습니다.")
        return raw.decode("utf-8-sig")
    except (OSError, UnicodeError):
        raise AppTokenError("앱 인증 파일을 읽을 수 없습니다. 앱의 인증 설정과 토큰 발급 상태를 확인하세요.") from None


def load_app_token(credentials, *, config_path=None, tokens_path=None, clock=None):
    """현재 설정과 앱의 국내 모의 키가 일치할 때만 고정 토큰과 공개 메타데이터를 반환한다."""
    if not isinstance(credentials, dict) or str(credentials.get("NH_ENV", "DEMO")).strip().upper() != "DEMO":
        raise AppTokenError("앱 토큰 검사는 국내 모의 환경 DEMO만 지원합니다.")
    try:
        import yaml
    except ImportError:
        raise AppTokenError("앱 인증 설정을 읽으려면 PyYAML 설치가 필요합니다.") from None
    base = Path.home() / "NHFutures" / "config"
    config_text = _read(config_path if config_path is not None else base / "config.yaml")
    token_text = _read(tokens_path if tokens_path is not None else base / "tokens.json")
    try:
        config = yaml.safe_load(config_text)
        tokens = json.loads(token_text)
    except (yaml.YAMLError, ValueError, RecursionError):
        raise AppTokenError("앱 인증 파일의 형식이 올바르지 않습니다.") from None
    if not isinstance(config, dict) or not isinstance(config.get("paper"), dict):
        raise AppTokenError("앱의 국내 모의 인증 설정이 없습니다.")
    paper = config["paper"]
    if "base_url" in paper and paper["base_url"] != "https://apidemo.futures.co.kr":
        raise AppTokenError("앱의 모의 API 서버 설정이 일치하지 않습니다.")
    domestic = paper.get("domestic")
    if not isinstance(domestic, dict):
        raise AppTokenError("앱의 국내 모의 인증 설정이 없습니다.")
    for app_key, env_key in (("app_key", "NH_APP_KEY"), ("app_secret", "NH_APP_SECRET")):
        value = credentials.get(env_key)
        if not isinstance(value, str) or not value.strip() or value != domestic.get(app_key):
            raise AppTokenError("앱과 현재 설정의 국내 모의 키·시크릿이 일치하지 않습니다.")
    entries = tokens.get("tokens") if isinstance(tokens, dict) else None
    record = entries.get("paper:domestic") if isinstance(entries, dict) else None
    if not isinstance(record, dict):
        raise AppTokenError("앱에 저장된 국내 모의 토큰이 없습니다. 모의 국내의 토큰 다시 받기를 사용하세요.")
    token = record.get("access_token")
    if (not isinstance(token, str) or not token.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in token)
            or len(token.strip().split()) != 1 or token.strip().lower().startswith("bearer ")):
        raise AppTokenError("앱에 저장된 국내 모의 토큰의 형식이 올바르지 않습니다.")
    if str(record.get("token_type", "")).strip().lower() != "bearer":
        raise AppTokenError("앱의 국내 모의 토큰 유형이 올바르지 않습니다.")
    scope = record.get("scopes")
    if "scopes" in record and scope != "S":
        raise AppTokenError("앱의 토큰이 국내 모의 환경에 해당하지 않습니다.")
    try:
        expiry = datetime.fromisoformat(record["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=KST)
        current = (clock or (lambda: datetime.now(KST)))()
        if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("invalid_clock")
    except (KeyError, TypeError, ValueError, OverflowError):
        raise AppTokenError("앱 토큰의 만료 시각을 확인할 수 없습니다.") from None
    if expiry < current + timedelta(seconds=30):
        raise AppTokenError("앱의 국내 모의 토큰이 만료됐거나 남은 시간이 부족합니다. 앱에서 토큰 다시 받기를 사용하세요.")
    return token.strip(), {"source": "app_cache", "token_obtained": True,
                           "expires_at": expiry.astimezone(KST).isoformat(),
                           "key_pair_matches_configuration": True,
                           "token_type_is_bearer": True,
                           "demo_scope_confirmed": True if scope == "S" else None}


class AppTokenSessionProvider(DemoSessionProvider):
    """계좌·시세가 앱 저장 토큰을 공유하며 토큰 자동 발급으로 우회하지 않는다.

    토큰 요청마다 파일을 다시 읽어 앱에서 갱신한 값과 현재 만료 상태를 확인한다.
    웹소켓 접속키는 상위 클래스의 별도 GET 요청으로 받는다.
    """

    def __init__(self, environ, transport=None, *, clock=None,
                 config_path=None, tokens_path=None):
        if not isinstance(environ, dict):
            raise AppTokenError("앱 토큰에는 국내 모의 인증 설정이 필요합니다.")
        super().__init__(environ=dict(environ), transport=transport, clock=clock)
        self.config_path = config_path
        self.tokens_path = tokens_path
        self._app_authentication = {"source": "app_cache", "token_obtained": False}

    @property
    def authentication_metadata(self):
        """파일 본문이나 인증값 없이 마지막 파일 검증 상태만 반환한다."""
        return dict(self._app_authentication)

    def get_access_token(self, *, force_refresh=False):
        # 갱신 요청도 파일만 다시 읽는다. 유효하지 않으면 이전 값으로 되돌아가지 않는다.
        self._app_authentication = {"source": "app_cache", "token_obtained": False}
        token, metadata = load_app_token(
            self.environ, config_path=self.config_path, tokens_path=self.tokens_path,
            clock=self.clock,
        )
        self._app_authentication = metadata
        return token
