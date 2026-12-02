"""Forecast lookup and a concise, data-based answer for weather questions."""

import re
from urllib.parse import urlencode

from . import web_search

_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_DAY = r"今天|今日|今早|今晚|明天|明日|后天"
_WEATHER = r"天气|气温|下雨|降雨|会下雪|雨伞|带伞|刮风"
_OUTDOOR = r"(?:适合|能不能|可不可以|可以|能|要不要)(?:去)?(?:出去玩|出门|户外|跑步|爬山|露营|散步)"
_OTHER_DATE = re.compile(r"\d{1,4}[-年/]\d{1,2}[-月/]\d{1,2}|\d{1,2}月\d{1,2}[日号]|(?:星期|周)[一二三四五六日天]|周末|未来|下周|昨天|前天")
_PLACED = re.compile(r"(?:^在|我(?:现在)?在|如果在|假如在)([\u3400-\u9fff]{2,15}?)(?=[，,。？?\s]|的?(?:" + _DAY + "|" + _WEATHER + r"|" + _OUTDOOR + r")|$)")
_INTRO = re.compile(r"^(?:(?:您好|你好|请问|想问|我想知道|帮我查(?:一下)?|查一下|查询|看看|请告诉我|在)[，,：:\s]*)+")
_CITY_END = re.compile(r"[，,。？?]|(?:的)?(?:" + _DAY + "|" + _WEATHER + "|" + _OUTDOOR + r")")

_CURRENT = "temperature_2m,weather_code"
_DAILY = "weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max,wind_speed_10m_max"
_HOURLY = "precipitation_probability,wind_speed_10m,weather_code"


def _location(question):
    named = _PLACED.search(question)
    if named:
        candidate = named.group(1)
    else:
        tail = _INTRO.sub("", question)
        tail = re.sub(r"^(?:" + _DAY + r"|现在|此刻)[，,\s]*", "", tail)
        if tail.startswith(("当地", "这边", "这儿", "这几天", "那")):
            return ""
        candidate = _CITY_END.split(tail, maxsplit=1)[0].strip().removesuffix("的")
    if len(candidate) > 2 and candidate.endswith("市"):
        candidate = candidate[:-1]
    return candidate if re.fullmatch(r"[\u3400-\u9fff]{2,15}|[A-Za-z][A-Za-z .'-]{1,39}", candidate) else ""


def _condition(code):
    if code == 0:
        return "晴"
    if code in (1, 2, 3):
        return ("大致晴朗", "局部多云", "阴")[code - 1]
    if code in (45, 48):
        return "有雾"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "有雨"
    if code in (71, 73, 75, 77, 85, 86):
        return "有雪"
    if code in (95, 96, 99):
        return "有雷暴"
    return "天气状况暂缺"


def _outdoor_advice(rain, wind, storm):
    if storm or wind >= 35:
        return "预报有雷暴或大风，安排室内活动更稳妥。"
    if rain >= 60:
        return "下雨的概率挺高，优先选室内。要出门就带把伞。"
    if rain >= 30:
        return "可以短时间出去走走，带把伞，留个室内备选。"
    return "看这段时间的雨和风，可以安排户外活动。"


def outing_from_forecast(data, source_id):
    condition = "、".join(data.get("period_conditions") or [data["condition"]])
    rain = data["precipitation_probability_percent"]
    wind = data["wind_kmh"]
    if not isinstance(rain, (int, float)) or not isinstance(wind, (int, float)):
        return f"{data['city']} {data['date']} {data['period']}预计{condition}。降水或风力数据还不全。[{source_id}]"
    text = (f"按{data['city']} {data['date']} {data['period']}的预报，{condition}，"
            f"降水概率最高 {rain:g}%，最大风速 {wind:g} km/h。[{source_id}]")
    if "有雾" in condition and not data["thunderstorm"] and wind < 35 and rain < 60:
        advice = "雾重时先选室内项目。等雾散、能见度好些，再安排户外。"
    else:
        advice = _outdoor_advice(rain, wind, data["thunderstorm"])
    return f"{text}\n{advice}"


def answer(question):
    outdoor = bool(re.search(_OUTDOOR, question))
    if not re.search(_WEATHER, question) and not (outdoor and re.search(_DAY, question)):
        return None
    if _OTHER_DATE.search(question) or re.search(r"接口|API|代码|程序|原理|歌词|电影|歌曲|英文怎么说", question, re.I):
        return None
    location = _location(question)
    if not location:
        return {"answer": "想查哪个城市的天气？给个城市名就行。", "web_sources": []}
    day = 2 if "后天" in question else 1 if re.search(r"明天|明日", question) else 0
    data = forecast(location, day, "remaining" if day == 0 and outdoor else "all")
    if "error" in data:
        return {"answer": data["error"], "web_sources": []}
    text = (f"{data['city']} {data['date']}预计{data['condition']}，"
            f"气温 {data['min_temperature_c']:g}–{data['max_temperature_c']:g} ℃。")
    if day == 0:
        current = data["current"]
        text += f"目前{current['condition']}，{current['temperature_c']:g} ℃。"
    rain = data["precipitation_probability_percent"]
    wind = data["wind_kmh"]
    text += f"\n{data['period']}降水概率最高 {rain:g}%，最大风速 {wind:g} km/h。[1]"
    if outdoor:
        text += "\n" + _outdoor_advice(rain, wind, data["thunderstorm"])
    return {"answer": text, "web_sources": [dict(data["sources"][0], id=1)]}


def forecast(location, day=0, window="all"):
    params = {"name": location, "count": 4, "language": "zh"}
    try:
        rows = web_search.get_json(_GEOCODING_URL, params).get("results", [])
        places = [row for row in rows if row.get("feature_code", "").startswith(("PPL", "ADM"))]
        if not places:
            return {"error": f"没搜到「{location}」。试试完整的城市名。"}
        place = places[0]
        label = place["name"]
        region = place.get("admin1") or place.get("country")
        if region and region != label:
            label = f"{label}（{region}）"
        params = {"latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
                  "forecast_days": 3, "current": _CURRENT, "daily": _DAILY, "hourly": _HOURLY}
        forecast = web_search.get_json(_FORECAST_URL, params)
        daily = forecast["daily"]
        current = forecast["current"]
        date = daily["time"][day]
        code = daily["weather_code"][day]
        low, high = daily["temperature_2m_min"][day], daily["temperature_2m_max"][day]
        rain, wind = daily["precipitation_probability_max"][day], daily["wind_speed_10m_max"][day]
        storm = code in (95, 96, 99)
        period = "全天"
        conditions = [_condition(code)]
        if window != "all":
            hourly = forecast["hourly"]
            if window == "remaining" and day == 0:
                current_hour = current["time"][:13]
                indices = [i for i, hour in enumerate(hourly["time"])
                           if hour.startswith(date) and hour[:13] >= current_hour][:6]
            else:
                start, end = {"morning": (6, 12), "afternoon": (12, 18),
                              "evening": (18, 24), "remaining": (0, 24)}[window]
                indices = [i for i, hour in enumerate(hourly["time"])
                           if hour.startswith(date) and start <= int(hour[11:13]) < end]
            if indices:
                rain = max(hourly["precipitation_probability"][i] for i in indices)
                wind = max(hourly["wind_speed_10m"][i] for i in indices)
                storm = any(hourly["weather_code"][i] in (95, 96, 99) for i in indices)
                conditions = list(dict.fromkeys(_condition(hourly["weather_code"][i]) for i in indices))
                period = f"{hourly['time'][indices[0]][11:16]}–{hourly['time'][indices[-1]][11:16]}"
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, web_search.SearchError):
        raise web_search.SearchError(f"暂时无法取得「{location}」的天气预报，请稍后再试。") from None
    result = {
        "city": label, "date": date, "period": period, "condition": _condition(code), "period_conditions": conditions,
        "min_temperature_c": low, "max_temperature_c": high, "precipitation_probability_percent": rain,
        "wind_kmh": wind, "thunderstorm": storm,
        "sources": [{"title": f"Open-Meteo · {label}天气预报", "url": _FORECAST_URL + "?" + urlencode(params)}],
    }
    if day == 0:
        result["current"] = {"local_time": current["time"], "condition": _condition(current["weather_code"]),
                             "temperature_c": current["temperature_2m"]}
    return result
