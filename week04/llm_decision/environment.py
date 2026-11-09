"""모델 환경은 선택한 파일 한 곳에서 읽고 NH 인증값은 제외한다."""
from pathlib import Path
import os
import re

LLM_KEYS = ('WEEK04_LLM_PROVIDER', 'RISK_LLM_PROVIDER', 'OPENAI_API_KEY', 'OPENAI_MODEL',
            'CODEX_MODEL', 'CODEX_REASONING_EFFORT', 'CODEX_EXECUTABLE',
            'ANTHROPIC_API_KEY', 'ANTHROPIC_MODEL', 'ANTHROPIC_EFFORT', 'ANTHROPIC_MAX_OUTPUT_TOKENS',
            'WEEK04_MAX_POSITION_LOSS_KRW', 'WEEK04_MIN_REWARD_RISK')
DEFAULT_ENV_FILE = Path(__file__).resolve().parents[1] / '.env'


def llm_settings(path=None):
    explicit = path is not None
    source = Path(path) if explicit else DEFAULT_ENV_FILE
    if explicit and not source.is_file():
        raise FileNotFoundError('Explicit LLM environment file does not exist')
    if source.is_file():
        values = {}
        for number, original in enumerate(source.read_text(encoding='utf-8-sig').splitlines(), 1):
            line = original.strip()
            if not line or line.startswith('#'):
                continue
            if '=' not in line:
                raise ValueError(f'환경 파일 {number}행의 형식을 확인하세요.')
            key, value = line.split('=', 1)
            key, value = key.strip(), value.strip()
            if key not in LLM_KEYS:
                continue
            if key in values:
                raise ValueError(f'환경 파일 {number}행에 모델 설정이 중복되어 있습니다.')
            if value.startswith(('"', "'")):
                quote = value[0]
                closing = value.find(quote, 1)
                if closing < 0 or (value[closing+1:].strip() and not value[closing+1:].strip().startswith('#')):
                    raise ValueError(f'환경 파일 {number}행의 따옴표를 확인하세요.')
                value = value[1:closing]
            else:
                value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
                if value.startswith('#'):
                    value = ''
            values[key] = value
        return values
    return {name: os.environ[name] for name in LLM_KEYS if os.environ.get(name)}


def provider_name(settings):
    """명시 설정을 우선하며 Claude 키만 있는 환경도 지원한다."""
    return settings.get('WEEK04_LLM_PROVIDER', settings.get('RISK_LLM_PROVIDER',
                        'anthropic' if 'ANTHROPIC_API_KEY' in settings else 'openai'))
