from __future__ import annotations

from gbp.client import GooglePlacesClient


def fetch_google_reviews(client: GooglePlacesClient, place_id: str) -> dict:
    """Fetch total review count and average rating from Google Places API.

    Uses the findplacefromtext endpoint with a known place_id to get
    user_ratings_total and rating in a single request — no OAuth needed.

    Returns:
        {
            "googleReviews": int,   # all-time total review count
            "googleRating": float,  # average star rating, e.g. 4.7
        }
    """
    data = client.get(
        "/place/details/json",
        {"place_id": place_id, "fields": "user_ratings_total,rating"},
    )
    result = data.get("result", {})
    return {
        "googleReviews": int(result.get("user_ratings_total", 0)),
        "googleRating": round(float(result.get("rating", 0.0)), 1),
    }
