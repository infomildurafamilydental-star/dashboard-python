import pytest
import respx
from httpx import Response

from gbp.client import GooglePlacesClient
from gbp.reviews import fetch_google_reviews

PLACE_ID = "ChIJC4h-32UEw2oRZx7QaHidltc"
BASE_URL = "https://maps.googleapis.com/maps/api"


@pytest.fixture
def google_client():
    """GooglePlacesClient with a fake API key — no real GCP calls."""
    client = GooglePlacesClient("fake-test-key")
    yield client
    client.close()


@pytest.fixture
def mock_places():
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        yield mock


def test_fetch_google_reviews_count_and_rating(mock_places, google_client):
    mock_places.get("/place/details/json").mock(
        return_value=Response(200, json={
            "result": {"user_ratings_total": 249, "rating": 4.7},
            "status": "OK",
        })
    )
    result = fetch_google_reviews(google_client, PLACE_ID)
    assert result["googleReviews"] == 249
    assert result["googleRating"] == 4.7


def test_fetch_google_reviews_rating_rounded_to_one_decimal(mock_places, google_client):
    mock_places.get("/place/details/json").mock(
        return_value=Response(200, json={
            "result": {"user_ratings_total": 10, "rating": 4.666666},
            "status": "OK",
        })
    )
    result = fetch_google_reviews(google_client, PLACE_ID)
    assert result["googleRating"] == 4.7


def test_fetch_google_reviews_empty(mock_places, google_client):
    mock_places.get("/place/details/json").mock(
        return_value=Response(200, json={"result": {}, "status": "OK"})
    )
    result = fetch_google_reviews(google_client, PLACE_ID)
    assert result["googleReviews"] == 0
    assert result["googleRating"] == 0.0


def test_fetch_google_reviews_returns_expected_keys(mock_places, google_client):
    mock_places.get("/place/details/json").mock(
        return_value=Response(200, json={
            "result": {"user_ratings_total": 5, "rating": 5.0},
            "status": "OK",
        })
    )
    result = fetch_google_reviews(google_client, PLACE_ID)
    assert set(result.keys()) == {"googleReviews", "googleRating"}
