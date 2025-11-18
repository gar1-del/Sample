from fastapi import FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings
from typing import Optional, Dict, Any
from datetime import datetime, timedelta
import httpx
import logging
import os

# ============================================================================
# CONFIGURATION
# ============================================================================

class Settings(BaseSettings):
    """Application settings"""
    EMNRD_BASE_URL: str = "https://api.emnrd.nm.gov"
    EMNRD_USERNAME: str = os.getenv("EMNRD_USERNAME", "tilan@apaluma.com")
    EMNRD_PASSWORD: str = os.getenv("EMNRD_PASSWORD", "Pataluma@2025")
    CORS_ORIGINS: list = ["http://localhost", "http://localhost:3000", "http://localhost:8000"]
    
    class Config:
        env_file = ".env"

settings = Settings()

# ============================================================================
# LOGGING
# ============================================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# ============================================================================
# PYDANTIC MODELS
# ============================================================================

class BaseResponse(BaseModel):
    """Base response model"""
    success: bool
    timestamp: str

# ============================================================================
# TOKEN MANAGER
# ============================================================================

class TokenManager:
    """Manages JWT tokens for EMNRD API authentication"""
    
    def __init__(self):
        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.token_expiry: Optional[datetime] = None
        self.base_url = settings.EMNRD_BASE_URL
        
    async def authenticate(self) -> bool:
        """Authenticate with EMNRD API and get tokens"""
        url = f"{self.base_url}/v1/OCD/Permitting/Authorization/Token/LoginCredentials"
        
        payload = {
            "UserName": settings.EMNRD_USERNAME,
            "Password": settings.EMNRD_PASSWORD
        }
        
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                
                data = response.json()
                self.access_token = data.get('AccessToken') or data.get('accessToken')
                self.refresh_token = data.get('RefreshToken') or data.get('refreshToken')
                self.token_expiry = datetime.now() + timedelta(minutes=55)
                
                logger.info("✓ Successfully authenticated with EMNRD API")
                return True
                
        except httpx.HTTPError as e:
            logger.error(f"✗ Authentication failed: {e}")
            raise Exception(f"Failed to authenticate with EMNRD API: {e}")
    
    async def refresh_access_token(self) -> bool:
        """Refresh the access token using refresh token"""
        url = f"{self.base_url}/v1/OCD/Permitting/Authorization/Token/RefreshToken"
        
        payload = {
            "UserName": settings.EMNRD_USERNAME,
            "RefreshToken": self.refresh_token
        }
        
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                
                data = response.json()
                self.access_token = data.get('AccessToken') or data.get('accessToken')
                self.refresh_token = data.get('RefreshToken') or data.get('refreshToken')
                self.token_expiry = datetime.now() + timedelta(minutes=55)
                
                logger.info("✓ Token refreshed successfully")
                return True
                
        except httpx.HTTPError as e:
            logger.error(f"✗ Token refresh failed, re-authenticating: {e}")
            return await self.authenticate()
    
    async def get_valid_token(self) -> str:
        """Get a valid access token, refreshing if necessary"""
        if not self.access_token or not self.token_expiry or datetime.now() >= self.token_expiry:
            if self.refresh_token:
                await self.refresh_access_token()
            else:
                await self.authenticate()
        
        return self.access_token

# ============================================================================
# EMNRD API CLIENT
# ============================================================================

class EMNRDClient:
    """Client for making requests to EMNRD Water Data API"""
    
    def __init__(self, token_manager: TokenManager):
        self.token_manager = token_manager
        self.base_url = settings.EMNRD_BASE_URL
        self.timeout = httpx.Timeout(30.0, connect=10.0)
    
    async def _make_request(self, method: str, endpoint: str, params: Optional[Dict] = None) -> Any:
        """Make an HTTP request to EMNRD API with automatic token management"""
        token = await self.token_manager.get_valid_token()
        
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }
        
        url = f"{self.base_url}{endpoint}"
        
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params
                )
                response.raise_for_status()
                return response.json()
                
        except httpx.HTTPError as e:
            logger.error(f"Request failed - {method} {endpoint}: {e}")
            raise Exception(f"EMNRD API request failed: {str(e)}")
    
    # Production endpoints
    async def get_production_summary_by_year(self, year: int) -> Dict:
        endpoint = "/v1/OCD/Permitting/WellProduction/ProductionInjection/Summary/Year"
        return await self._make_request("GET", endpoint, params={"Year": year})
    
    async def get_production_summary_by_county(self, year: Optional[int], month: Optional[int]) -> Dict:
        endpoint = "/v1/OCD/Permitting/WellProduction/ProductionInjection/Summary/County"
        params = {}
        if year:
            params["Year"] = year
        if month:
            params["Month"] = month
        return await self._make_request("GET", endpoint, params=params)
    
    async def get_well_production_detail(self, well_api: str, start_year: Optional[int] = None,
                                        start_month: Optional[int] = None, end_year: Optional[int] = None,
                                        end_month: Optional[int] = None) -> Dict:
        if all([start_year, start_month, end_year, end_month]):
            endpoint = f"/v1/OCD/Permitting/Well/ProductionInjection/Detail/{well_api}/{start_year}/{start_month}/{end_year}/{end_month}"
        else:
            endpoint = f"/v1/OCD/Permitting/Well/ProductionInjection/Detail/{well_api}"
        return await self._make_request("GET", endpoint)
    
    # Well endpoints
    async def search_wells(self, page_size: int, page_index: int, **filters) -> Dict:
        endpoint = f"/v1/OCD/Permitting/Well/Search/{page_size}/{page_index}"
        return await self._make_request("GET", endpoint, params=filters)
    
    async def get_well_details(self, well_api: str, include_production: bool = False,
                               include_completions: bool = False, include_incidents: bool = False) -> Dict:
        endpoint = f"/v1/OCD/Permitting/Well/{well_api}"
        params = {}
        if include_production:
            params["IncludeProduction"] = "true"
        if include_completions:
            params["IncludeCompletions"] = "true"
        if include_incidents:
            params["IncludeIncidents"] = "true"
        return await self._make_request("GET", endpoint, params=params)
    
    # Incident endpoints
    async def search_water_incidents(self, page_size: int, page_index: int, **filters) -> Dict:
        endpoint = f"/v1/OCD/Permitting/Incident/Search/WaterRelated/{page_size}/{page_index}"
        return await self._make_request("GET", endpoint, params=filters)
    
    # Water management endpoints
    async def get_water_disposition_summary(self, year: int) -> Dict:
        endpoint = "/v1/OCD/Permitting/WaterDisposition/Summary/Year"
        return await self._make_request("GET", endpoint, params={"Year": year})
    
    async def get_water_use_summary(self, year: int) -> Dict:
        endpoint = "/v1/OCD/Permitting/WaterUse/Summary/Year"
        return await self._make_request("GET", endpoint, params={"Year": year})
    
    # Operator endpoints
    async def search_operators(self, page_size: int, page_index: int, **filters) -> Dict:
        endpoint = f"/v1/OCD/Permitting/Operator/Search/{page_size}/{page_index}"
        return await self._make_request("GET", endpoint, params=filters)
    
    async def get_operator_production_summary(self, year: int) -> Dict:
        endpoint = f"/v1/OCD/Permitting/Operator/ProductionInjectionSummaryByYear/{year}"
        return await self._make_request("GET", endpoint)

# ============================================================================
# FASTAPI APPLICATION
# ============================================================================

app = FastAPI(
    title="NM Water Data API Proxy",
    description="Apaluma's FastAPI proxy for New Mexico EMNRD Water Data Act API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc"
)

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize services
token_manager = TokenManager()
emnrd_client = EMNRDClient(token_manager)

# ============================================================================
# ENDPOINTS
# ============================================================================

@app.get("/", tags=["Health"])
async def root():
    """Root endpoint - API health check"""
    return {
        "status": "online",
        "service": "NM Water Data API Proxy",
        "version": "1.0.0",
        "timestamp": datetime.now().isoformat()
    }

@app.get("/health", tags=["Health"])
async def health_check():
    """Health check endpoint"""
    try:
        token = await token_manager.get_valid_token()
        emnrd_status = "connected" if token else "disconnected"
    except:
        emnrd_status = "error"
    
    return {
        "status": "healthy",
        "emnrd_api": emnrd_status,
        "timestamp": datetime.now().isoformat()
    }

# ENDPOINT 1: Yearly Production Summary
@app.get("/api/v1/production/summary/year", tags=["Production Data"])
async def get_production_summary_by_year(
    year: int = Query(..., description="Year (e.g., 2023)", ge=2000, le=2024)
):
    """Get oil, gas, and water production summary for a specific year"""
    try:
        logger.info(f"Fetching production summary for year: {year}")
        data = await emnrd_client.get_production_summary_by_year(year)
        return {"success": True, "year": year, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        logger.error(f"Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 2: Production Summary by County
@app.get("/api/v1/production/summary/county", tags=["Production Data"])
async def get_production_summary_by_county(
    year: Optional[int] = Query(None, ge=2000, le=2024),
    month: Optional[int] = Query(None, ge=1, le=12)
):
    """Get production summary grouped by county"""
    try:
        data = await emnrd_client.get_production_summary_by_county(year, month)
        return {"success": True, "year": year, "month": month, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 3: Search Wells
@app.get("/api/v1/wells/search", tags=["Wells"])
async def search_wells(
    page_size: int = Query(100, ge=1, le=1000),
    page_index: int = Query(0, ge=0),
    county: Optional[str] = None,
    well_status: Optional[str] = None,
    operator_name: Optional[str] = None
):
    """Search for oil/gas wells with filters"""
    try:
        filters = {}
        if county:
            filters["County"] = county
        if well_status:
            filters["WellStatus"] = well_status
        if operator_name:
            filters["OperatorName"] = operator_name
        
        data = await emnrd_client.search_wells(page_size, page_index, **filters)
        return {"success": True, "filters": filters, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 4: Well Production Detail
@app.get("/api/v1/wells/{well_api}/production", tags=["Wells"])
async def get_well_production(
    well_api: str,
    start_year: Optional[int] = None,
    start_month: Optional[int] = None,
    end_year: Optional[int] = None,
    end_month: Optional[int] = None
):
    """Get production detail for a specific well"""
    try:
        data = await emnrd_client.get_well_production_detail(well_api, start_year, start_month, end_year, end_month)
        return {"success": True, "well_api": well_api, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 5: Well Details
@app.get("/api/v1/wells/{well_api}", tags=["Wells"])
async def get_well_details(
    well_api: str,
    include_production: bool = False,
    include_completions: bool = False,
    include_incidents: bool = False
):
    """Get comprehensive information about a specific well"""
    try:
        data = await emnrd_client.get_well_details(well_api, include_production, include_completions, include_incidents)
        return {"success": True, "well_api": well_api, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 6: Water-Related Incidents
@app.get("/api/v1/incidents/water-related", tags=["Incidents"])
async def search_water_incidents(
    page_size: int = Query(100, ge=1, le=1000),
    page_index: int = Query(0, ge=0),
    county: Optional[str] = None
):
    """Search for water contamination and spill incidents"""
    try:
        filters = {}
        if county:
            filters["County"] = county
        
        data = await emnrd_client.search_water_incidents(page_size, page_index, **filters)
        return {"success": True, "filters": filters, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 7: Water Disposition Summary
@app.get("/api/v1/water/disposition/summary", tags=["Water Management"])
async def get_water_disposition_summary(
    year: int = Query(..., ge=2000, le=2024)
):
    """Get summary of where produced water is disposed"""
    try:
        data = await emnrd_client.get_water_disposition_summary(year)
        return {"success": True, "year": year, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 8: Water Use Summary
@app.get("/api/v1/water/use/summary", tags=["Water Management"])
async def get_water_use_summary(
    year: int = Query(..., ge=2000, le=2024)
):
    """Get summary of water used for hydraulic fracturing"""
    try:
        data = await emnrd_client.get_water_use_summary(year)
        return {"success": True, "year": year, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 9: Search Operators
@app.get("/api/v1/operators/search", tags=["Operators"])
async def search_operators(
    page_size: int = Query(100, ge=1, le=1000),
    page_index: int = Query(0, ge=0),
    operator_name: Optional[str] = None
):
    """Search for oil and gas operators"""
    try:
        filters = {}
        if operator_name:
            filters["OperatorName"] = operator_name
        
        data = await emnrd_client.search_operators(page_size, page_index, **filters)
        return {"success": True, "filters": filters, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ENDPOINT 10: Operator Production Summary
@app.get("/api/v1/operators/production-summary", tags=["Operators"])
async def get_operator_production_summary(
    year: int = Query(..., ge=2000, le=2024)
):
    """Get production summary by operator for a specific year"""
    try:
        data = await emnrd_client.get_operator_production_summary(year)
        return {"success": True, "year": year, "data": data, "timestamp": datetime.now().isoformat()}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ============================================================================
# STARTUP EVENT
# ============================================================================

@app.on_event("startup")
async def startup_event():
    """Initialize services on startup"""
    logger.info("🚀 Starting NM Water Data API Proxy...")
    try:
        await token_manager.authenticate()
        logger.info("✓ Ready to serve requests!")
    except Exception as e:
        logger.error(f"✗ Startup failed: {e}")

# ============================================================================
# ERROR HANDLERS
# ============================================================================

@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={"success": False, "error": exc.detail, "timestamp": datetime.now().isoformat()}
    )

@app.exception_handler(Exception)
async def general_exception_handler(request, exc):
    logger.error(f"Unhandled exception: {exc}")
    return JSONResponse(
        status_code=500,
        content={"success": False, "error": "Internal server error", "timestamp": datetime.now().isoformat()}
    )

# ============================================================================
# MAIN
# ============================================================================

if __name__ == "__main__":
    import uvicorn
    import os
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("fastapi_single_file:app", host="0.0.0.0", port=port, reload=False)