from typing import Any
import json
import traceback
import azure.functions as func
from utils.logger import get_logger

logger = get_logger('CommunityDetection.Routes')


def register_routes(app: func.FunctionApp):
    logger.info('CommunityDetection: Registering routes')

    @app.route(route="detectCommunities", auth_level=func.AuthLevel.ANONYMOUS)
    def route_detect_communities(req: func.HttpRequest) -> func.HttpResponse:
        try:
            logger.info('CommunityDetection: detectCommunities invoked')
            from .functions import detectCommunities
            return detectCommunities(req)
        except Exception:
            tb = traceback.format_exc()
            logger.error(f'Unhandled exception in detectCommunities handler:\n{tb}')
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error'}), status_code=500, mimetype='application/json')

    logger.info('CommunityDetection: Routes registered successfully')
    return None
