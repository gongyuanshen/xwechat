"""启动隔离 AI 任务库与正式 HTTP 界面，在合成账号中验证指定模型。"""
import argparse
from ai_validation import agent_model, agent_options, synthetic_data
import os
from pathlib import Path


def main(args):
    synthetic_data(args.data, args.account)
    os.environ['WECHAT_TOOL_UI_DIR'] = str(args.ui.resolve())
    from wechat_decrypt_tool.ai.storage import AIStore
    from wechat_decrypt_tool.ai import service as ai_module
    from wechat_decrypt_tool.ai import agent_service as agent_module
    store = AIStore(args.state.resolve())
    models, _, _ = agent_model(args, store, args.account)
    ai_module._service = ai_module.AIService(store, models)
    agent_module._agent = agent_module.AgentService(ai_module._service)
    import uvicorn
    from wechat_decrypt_tool.api import app
    uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    agent_options(parser)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--account', required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--ui', type=Path, default=Path('frontend/.output/public'))
    parser.add_argument('--port', type=int, default=10592)
    main(parser.parse_args())
