from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Dentally
    dentally_api_key: str
    dentally_site_id: str = "32bc4e7a-50ca-4020-8e54-72e1578f1e5c"
    dentally_base_url: str = "https://api.apac.dentally.com/v1"

    # GCP / Firestore
    gcp_project_id: str = "stock-management-cb644"
    google_application_credentials: str = ""

    # Firestore collections
    firestore_collection_kpi: str = "kpi_snapshots"
    firestore_shadow_collection_kpi: str = "kpi_snapshots_v2"

    # Google Places API (API key only — no OAuth needed)
    google_places_api_key: str = ""
    google_place_id: str = "ChIJC4h-32UEw2oRZx7QaHidltc"  # Mildura Family Dental

    # Clinic physical capacity (used for chair utilisation calculation)
    clinic_chairs: int = 2
    clinic_hours_weekday: int = 12   # Mon–Fri
    clinic_hours_saturday: int = 8   # Sat only; Sun = closed

    # Runtime behaviour
    shadow_mode: bool = True
    # Comma-separated Dentally IDs of non-clinical practitioners to exclude from KPI snapshots.
    # Stored as str to avoid pydantic-settings attempting JSON-parse of list fields from env vars.
    excluded_practitioner_ids: str = ""
    # Override for backfill (YYYY-MM-DD). Empty string means "use yesterday".
    target_date: str = ""
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    def get_excluded_practitioner_ids(self) -> list[str]:
        return [x.strip() for x in self.excluded_practitioner_ids.split(",") if x.strip()]

    def resolved_target_date(self) -> date:
        if self.target_date:
            return date.fromisoformat(self.target_date)
        aest = timezone(timedelta(hours=10))
        now_aest = datetime.now(tz=aest)
        # After 8pm AEST the clinic day is done — report on today, not yesterday
        if now_aest.hour >= 20:
            return now_aest.date()
        return now_aest.date() - timedelta(days=1)

    def active_kpi_collection(self) -> str:
        """Returns the collection to write KPI snapshots to.

        In shadow mode this is the v2 collection. In live mode it's the
        production collection.
        """
        if self.shadow_mode:
            return self.firestore_shadow_collection_kpi
        return self.firestore_collection_kpi


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
