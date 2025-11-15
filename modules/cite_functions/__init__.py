
import azure.functions as func
from utils.logger import get_logger

logger = get_logger('CiteFunctions.Routes')


def register_routes(app: func.FunctionApp):

    logger.info('CiteFunctions: Registering routes')
    from .functions import lookup_doi, get_references, get_referred_by






    logger.info('CiteFunctions: Routes registered successfully')
