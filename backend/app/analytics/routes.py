import logging

from fastapi import APIRouter, FastAPI

from app.analytics.ab_tests.routes import add_ab_tests_analytics_routes
from app.analytics.institutions.routes import add_institutions_routes
from app.analytics.users.routes import add_users_routes
from app.analytics.adoption_trends.routes import add_adoption_trends_routes
from app.analytics.stats.routes import add_stats_routes
from app.analytics.career_readiness.routes import add_career_readiness_analytics_routes
from app.analytics.job_demand.routes import add_job_demand_analytics_routes
from app.analytics.skills_discovery.routes import add_skills_discovery_analytics_routes
from app.analytics.skills_supply.routes import add_skills_supply_analytics_routes
from app.analytics.sector_engagement.routes import add_sector_engagement_routes
from app.analytics.career_explorer.routes import add_career_explorer_analytics_routes
from app.analytics.modules.routes import add_module_analytics_routes
from app.analytics.reach.routes import add_reach_routes
from app.analytics.jobseekers.routes import add_job_seekers_routes
from app.analytics.demographics.routes import add_demographics_routes
from app.users.auth import Authentication

logger = logging.getLogger(__name__)


def add_analytics_routes(app: FastAPI, auth: Authentication):
    # Students is authenticated with an admin / institution-staff JWT.
    users_router = APIRouter(prefix="/students", tags=["analytics", "users"])
    add_users_routes(users_router, auth)
    app.include_router(users_router)

    analytics_router = APIRouter(prefix="/analytics", tags=["analytics"])
    add_institutions_routes(analytics_router, auth)
    add_adoption_trends_routes(analytics_router, auth)
    add_stats_routes(analytics_router, auth)
    add_career_readiness_analytics_routes(analytics_router, auth)
    add_job_demand_analytics_routes(analytics_router, auth)
    add_skills_discovery_analytics_routes(analytics_router, auth)
    add_skills_supply_analytics_routes(analytics_router, auth)
    add_sector_engagement_routes(analytics_router, auth)
    add_career_explorer_analytics_routes(analytics_router, auth)
    # Reach, module, job seekers and demographics analytics are server-to-server (api-key auth), not admin-JWT like the routes above.
    add_reach_routes(analytics_router)
    add_module_analytics_routes(analytics_router)  # registers both /modules/build-your-profile and /modules/job-readiness
    add_job_seekers_routes(analytics_router)
    add_demographics_routes(analytics_router)
    add_ab_tests_analytics_routes(analytics_router)
    app.include_router(analytics_router)
