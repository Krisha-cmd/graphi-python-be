"""
Main Azure Functions App
Centralized function registration and routing
"""
import azure.functions as func
from utils.logger import get_logger


from modules.test_functions import register_routes as register_test_routes
from modules.cite_functions import register_routes as register_cite_routes
from modules.search_functions import register_routes as register_search_routes

from modules.process_functions import register_routes as register_process_routes
from modules.relevant_functions import register_routes as register_relevant_routes
from modules.communityDetection import register_routes as register_community_routes


logger = get_logger('MainApp')

app = func.FunctionApp()


logger.info('MainApp: Starting route registration')


register_test_routes(app)


register_cite_routes(app)



register_search_routes(app)



register_process_routes(app)

register_relevant_routes(app)


register_community_routes(app)

logger.info('MainApp: All routes registered successfully')

