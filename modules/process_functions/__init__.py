
import json
import traceback
import azure.functions as func
from utils.logger import get_logger


from . import functions as _impl

logger = get_logger('ProcessFunctions.Routes')


def register_routes(app: func.FunctionApp):

    logger.info('ProcessFunctions: Registering routes')

    @app.route(route="getReferences", auth_level=func.AuthLevel.ANONYMOUS)
    def get_references(req: func.HttpRequest) -> func.HttpResponse:
        try:
            logger.info(f"getReferences invoked; params={dict(req.params)}")
            try:
                body_preview = req.get_body().decode('utf-8', errors='ignore')[:2000]
            except Exception:
                body_preview = '<unavailable>'
            logger.debug(f"getReferences body preview: {body_preview}")
            return _impl.getReferences(req)
        except Exception:
            tb = traceback.format_exc()
            logger.error(f"Unhandled exception in getReferences handler:\n{tb}")
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error', 'detail': str(tb).splitlines()[-1] if tb else ''}), status_code=500, mimetype='application/json')

    @app.route(route="getCitating", auth_level=func.AuthLevel.ANONYMOUS)
    def get_citating(req: func.HttpRequest) -> func.HttpResponse:
        try:
            logger.info(f"getCitating invoked; params={dict(req.params)}")
            try:
                body_preview = req.get_body().decode('utf-8', errors='ignore')[:2000]
            except Exception:
                body_preview = '<unavailable>'
            logger.debug(f"getCitating body preview: {body_preview}")
            return _impl.getCitating(req)
        except Exception:
            tb = traceback.format_exc()
            logger.error(f"Unhandled exception in getCitating handler:\n{tb}")
            return func.HttpResponse(json.dumps({'statusMessage': 'ERROR', 'message': 'Internal server error', 'detail': str(tb).splitlines()[-1] if tb else ''}), status_code=500, mimetype='application/json')

    logger.info('ProcessFunctions: Routes registered successfully')

# from .functions import getReferences, getCitating

# logger = get_logger('ProcessFunctions.Routes')


# import azure.functions as func
# from utils.logger import get_logger


# from . import functions as _impl

# logger = get_logger('ProcessFunctions.Routes')


# def register_routes(app: func.FunctionApp):

#     logger.info('ProcessFunctions: Registering routes')

#     @app.route(route="getReferences", auth_level=func.AuthLevel.ANONYMOUS)
#     def get_references(req: func.HttpRequest) -> func.HttpResponse:
#         logger.info('ProcessFunctions: getReferences route accessed')
#         return _impl.getReferences(req)

#     @app.route(route="getCitating", auth_level=func.AuthLevel.ANONYMOUS)
#     def get_citating(req: func.HttpRequest) -> func.HttpResponse:
#         logger.info('ProcessFunctions: getCitating route accessed')
#         return _impl.getCitating(req)

#     logger.info('ProcessFunctions: Routes registered successfully')

    

 