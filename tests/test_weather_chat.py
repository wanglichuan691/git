import unittest
from unittest.mock import patch

from ai_service.model import weather


class WeatherChatTests(unittest.TestCase):
    def test_outing_question_uses_geocoder_and_remaining_local_hours(self):
        places = {"results": [{"name": "重庆", "admin1": "重庆市", "feature_code": "PPLA",
                               "latitude": 29.56, "longitude": 106.55}]}
        forecast = {
            "current": {"time": "2026-11-27T14:15", "temperature_2m": 16, "weather_code": 3},
            "daily": {"time": ["2026-11-27"], "weather_code": [61], "temperature_2m_min": [13],
                      "temperature_2m_max": [18], "precipitation_probability_max": [95], "wind_speed_10m_max": [9]},
            "hourly": {"time": ["2026-11-27T09:00", "2026-11-27T14:00", "2026-11-27T15:00"],
                       "weather_code": [61, 3, 3], "precipitation_probability": [95, 4, 8], "wind_speed_10m": [9, 6, 7]},
        }
        with patch.object(weather.web_search, "get_json", side_effect=[places, forecast]) as fetch:
            result = weather.answer("如果我在重庆，今天适合出去玩吗")
        self.assertEqual(fetch.call_args_list[0].args[1]["name"], "重庆")
        self.assertIn("2026-11-27", result["answer"])
        self.assertIn("14:00–15:00降水概率最高 8%", result["answer"])
        self.assertIn("可以安排户外活动", result["answer"])
        self.assertTrue(result["web_sources"][0]["url"].startswith("https://api.open-meteo.com/v1/forecast?"))

    def test_asks_for_location_and_avoids_non_weather_questions(self):
        with patch.object(weather.web_search, "get_json") as fetch:
            self.assertIn("哪个城市", weather.answer("今天适合出去玩吗")["answer"])
            self.assertIsNone(weather.answer("重庆今天有哪些展览"))
            self.assertIsNone(weather.answer("怎么调用天气 API"))
            fetch.assert_not_called()
        self.assertEqual(weather._location("现在重庆市天气怎么样"), "重庆")


if __name__ == "__main__":
    unittest.main()
