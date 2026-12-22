"""Isolated CLI model tests never infer a provider, account or grant from a desktop profile."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class AcceptanceSetupError(ValueError):
    """Explicit safe configuration errors; never contains provider credentials."""
    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


def isolated_model(config, store, feature, preflight, approval, *, account, api_key_env=None, existing=False, compatible=False):
    from wechat_decrypt_tool.ai import model_access, model_switch
    from wechat_decrypt_tool.ai.model_selection import reference, selected_profile
    from wechat_decrypt_tool.ai.providers import ModelService
    from wechat_decrypt_tool.ai.schemas import ProviderInput

    if not config or not config.resolve().is_relative_to((ROOT / 'tmp').resolve()) or not config.is_file():
        raise AcceptanceSetupError('Specify a synthetic --model-config JSON file under this checkout tmp')
    try:
        settings = ProviderInput.model_validate_json(config.read_text(encoding='utf-8'))
    except ValueError:
        raise AcceptanceSetupError('Invalid test configuration; use one ProviderInput without credentials') from None
    if settings.api_key or settings.saved_models:
        raise AcceptanceSetupError('Use one explicit model; never put credentials in the test configuration')
    if compatible:
        settings.model_overrides = settings.model_overrides.model_copy(update={'tool_call': False})
    models = ModelService(store)
    if existing:
        profile = selected_profile(models, feature)
        if (profile['base_url'], profile['protocol'], profile['provider'], profile['model']) != (
                settings.base_url, settings.protocol, settings.provider, settings.model):
            raise AcceptanceSetupError('The selected service no longer matches this run')
    else:
        if store.list('profile'):
            raise AcceptanceSetupError('Use a fresh isolated output directory')
        profile = model_switch.write_profile(models, settings)
        change = model_switch.Change(version=0, bindings={feature: reference(profile)})
        preview = model_switch.switch(models, change, preview=True)
        model_switch.switch(models, change.model_copy(update={'proof': preview['proof']}), preview=False)
    if not preflight:
        if not approval or approval != model_access.recipient(profile):
            raise AcceptanceSetupError('Approve this synthetic test destination explicitly with --approve-recipient')
        if api_key_env:
            key = os.environ.get(api_key_env, '').strip()
            if not key:
                raise AcceptanceSetupError('The requested test credential was not set')
            resolve = models.resolve
            def resolve_test(*args, **kwargs):
                current = resolve(*args, **kwargs)
                if current['id'] != profile['id'] or model_access.recipient(current) != approval:
                    raise AcceptanceSetupError('The approved service changed')
                return current | {'api_key': key}
            models.resolve = resolve_test
        model_access.consent(store, account, feature, profile, approval)
        profile = model_access.target(models, account, feature)
    else:
        profile = selected_profile(models, feature)
    return models, profile, reference(profile).model_dump()


def synthetic_data(directory, account):
    root = (Path(directory) / 'output/databases').resolve()
    if (not root.is_relative_to((ROOT / 'tmp').resolve()) or not (root / account).is_dir() or
            (root / account).resolve().parent != root or Path(account).name != account):
        raise AcceptanceSetupError('Explicit synthetic account data under the checkout tmp folder is required')
    os.environ['WECHAT_TOOL_DATA_DIR'] = str(Path(directory).resolve())
    os.environ['WECHAT_TOOL_OUTPUT_DIR'] = str((Path(directory) / 'output').resolve())


def agent_options(parser):
    parser.add_argument('--model-config', type=Path, required=True, help='One credential-free ProviderInput JSON under tmp')
    parser.add_argument('--approve-recipient', required=True, help='Exact normalized URL for synthetic data and model charges')
    parser.add_argument('--api-key-env', help='Name of an explicitly supplied test key environment variable')


def agent_model(args, store, account, *, existing=False, compatible=False):
    from wechat_decrypt_tool.ai.model_selection import routing
    models, profile, choice = isolated_model(args.model_config, store, 'agent', False, args.approve_recipient,
        account=account, api_key_env=args.api_key_env, existing=existing, compatible=compatible)
    return models, profile, dict(selected_model=choice, routing_version=routing(store).version)
