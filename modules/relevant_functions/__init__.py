from typing import Any
import json
import traceback
import azure.functions as func
from utils.logger import get_logger

logger = get_logger('RelevantFunctions.Routes')


def register_routes(app: func.FunctionApp):
    logger.info('RelevantFunctions: Registering routes')

    @app.route(route="getRelevantWorks", auth_level=func.AuthLevel.ANONYMOUS)
    def route_get_relevant_works(req: func.HttpRequest) -> func.HttpResponse:
        try:
            logger.info('RelevantFunctions: getRelevantWorks invoked')
            from .functions import getRelevantWorks
            return getRelevantWorks(req)
        except Exception:
            tb = traceback.format_exc()
            logger.error(f'Unhandled exception in getRelevantWorks handler:\n{tb}')
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error'}), status_code=500, mimetype='application/json')

    logger.info('RelevantFunctions: Routes registered successfully')
    return None
