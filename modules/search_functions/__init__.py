"""
SearchFunctions module
Contains all search-related Azure Functions
"""
import azure.functions as func
from utils.logger import get_logger
from .functions import search_openalex_list

logger = get_logger('SearchFunctions.Routes')


def register_routes(app: func.FunctionApp):

    logger.info('SearchFunctions: Registering routes')

    @app.route(route="cite/search", auth_level=func.AuthLevel.ANONYMOUS)
    def CiteSearch(req: func.HttpRequest) -> func.HttpResponse:
        logger.info('SearchFunctions: search route accessed')
        return search_openalex_list(req)

    logger.info('SearchFunctions: Routes registered successfully')
