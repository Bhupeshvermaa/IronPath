-- Local development only: the login the API uses. It switches to app_api or coach_engine
-- per pool with SET ROLE. Run after migrations. Use a real secret outside development.
CREATE ROLE ironpath_service LOGIN PASSWORD 'dev-only-password';
GRANT app_api, coach_engine TO ironpath_service;
