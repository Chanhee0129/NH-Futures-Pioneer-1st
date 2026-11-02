"""Bounded, tool-disabled CLI inference using the user's existing Codex login.

Only public metadata is sent on stdin. No auth files are read by this module.
No model-generated commands execute. No API key or broker object reaches the model.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


class CodexClient:
    provider = 'codex_exec'
    inference_kind = 'REAL_LLM'

    def __init__(self, *, executable=None, run=subprocess.run):
        self.executable = executable or shutil.which('codex')
        if not self.executable:
            raise ValueError('llm_codex_cli_missing')
        self.run = run
        self.cli_version = None

    def infer(self, payload, policy):
        # A clean directory and config isolate inference from repository instructions.
        with tempfile.TemporaryDirectory(prefix='eist-semantic-') as folder:
            schema = Path(folder) / 'schema.json'
            schema.write_text(json.dumps(policy['_schema']), encoding='utf-8')
            args = [self.executable, 'exec', '--ignore-user-config', '--ephemeral',
                    '--sandbox', 'read-only', '--skip-git-repo-check', '--color', 'never',
                    '--json', '--output-schema', str(schema), '--model', policy['model']]
            overrides = {
                'approval_policy': 'never', 'web_search': 'disabled',
                'features.shell_tool': False, 'features.apps': False,
                'features.multi_agent': False, 'features.hooks': False,
                'features.memories': False, 'features.plugins': False,
                'features.browser_use': False, 'features.browser_use_external': False,
                'features.js_repl': False, 'features.apply_patch_freeform': False,
                'project_doc_max_bytes': 0, 'mcp_servers': {},
            }
            for key, value in overrides.items():
                # TOML object syntax for an empty map; all other values use JSON-compatible TOML.
                args.extend(['-c', key + '=' + ('{}' if value == {} else json.dumps(value))])
            args.append('-')
            allowed_env = {'PATH', 'PATHEXT', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP',
                           'USERPROFILE', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA',
                           'CODEX_HOME', 'SYSTEMDRIVE'}
            env = {k: v for k, v in os.environ.items() if k.upper() in allowed_env}
            env['PYTHONIOENCODING'] = 'utf-8'
            if self.cli_version is None:
                result = self.run([self.executable, '--version'], capture_output=True, text=True,
                                  encoding='utf-8', errors='replace', timeout=10, env=env)
                self.cli_version = result.stdout.strip()[:100]
            prompt = policy['_prompt_file'] + '\nINPUT:\n' + json.dumps(payload, ensure_ascii=False)
            try:
                proc = self.run(args, input=prompt, cwd=folder, env=env, capture_output=True,
                                text=True, encoding='utf-8', errors='replace',
                                timeout=policy['timeout_seconds'])
            except subprocess.TimeoutExpired:
                raise ValueError('llm_timeout_no_retry') from None
            if proc.returncode:
                raise ValueError('llm_cli_failed_no_retry')
            messages, usage, tool_calls, finished = [], None, 0, False
            for line in proc.stdout.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    raise ValueError('llm_cli_non_json_output') from None
                item = event.get('item') or {}
                if event.get('type') == 'item.completed' and item.get('type') == 'agent_message':
                    messages.append(item.get('text', ''))
                if event.get('type') == 'item.completed' and item.get('type') not in (
                        'agent_message', 'reasoning'):
                    tool_calls += 1
                if event.get('type') == 'turn.completed':
                    finished = True
                    usage = event.get('usage')
                if event.get('type') in ('error', 'turn.failed'):
                    raise ValueError('llm_turn_failed')
            if not finished or not messages:
                raise ValueError('llm_incomplete_response')
            text = messages[-1]
            if len(text) > 12000:
                raise ValueError('llm_response_too_large')
            return {'text': text, 'usage': usage, 'tool_calls': tool_calls,
                    'cli_version': self.cli_version}
