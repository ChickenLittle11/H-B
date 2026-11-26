from __future__ import annotations

from typing import Any

import httpx

from jarvis.tools.context import ToolContext, ToolFunction

_WMO_CODES_IT: dict[int, str] = {
    0: "Sereno",
    1: "Prevalentemente sereno",
    2: "Parzialmente nuvoloso",
    3: "Nuvoloso",
    45: "Nebbia",
    48: "Nebbia con brina",
    51: "Pioviggine leggera",
    53: "Pioviggine moderata",
    55: "Pioviggine intensa",
    61: "Pioggia leggera",
    63: "Pioggia moderata",
    65: "Pioggia forte",
    71: "Neve leggera",
    73: "Neve moderata",
    75: "Neve forte",
    80: "Rovesci leggeri",
    81: "Rovesci moderati",
    82: "Rovesci forti",
    95: "Temporale",
    96: "Temporale con grandine",
    99: "Temporale forte con grandine",
}


def fetch_weather_summary(city: str) -> dict[str, Any]:
    """Recupera meteo attuale e previsioni di oggi/domani via Open-Meteo (100% gratis, zero API key)."""
    clean_city = city.strip()
    if not clean_city:
        return {"ok": False, "errore": "Specifica una città (es. Milano, Roma, Napoli)."}

    try:
        with httpx.Client(timeout=12.0) as client:
            geo = client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": clean_city, "count": 1, "language": "it", "format": "json"},
            )
            geo.raise_for_status()
            results = geo.json().get("results") or []
            if not results:
                return {"ok": False, "errore": f"Città '{clean_city}' non trovata."}

            place = results[0]
            lat = place["latitude"]
            lon = place["longitude"]
            resolved_name = place.get("name", clean_city)
            country = place.get("country", "")

            forecast = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "timezone": "auto",
                    "forecast_days": 3,
                },
            )
            forecast.raise_for_status()
            data = forecast.json()
    except Exception as exc:
        return {"ok": False, "errore": f"Impossibile leggere il meteo ora: {exc}"}

    cur = data.get("current", {})
    daily = data.get("daily", {})
    cur_code = int(cur.get("weather_code", 0))

    days: list[dict[str, Any]] = []
    dates = daily.get("time") or []
    for i, d_str in enumerate(dates[:3]):
        d_code = int((daily.get("weather_code") or [0])[i])
        days.append(
            {
                "data": d_str,
                "condizione": _WMO_CODES_IT.get(d_code, "Variabile"),
                "min_c": (daily.get("temperature_2m_min") or [None])[i],
                "max_c": (daily.get("temperature_2m_max") or [None])[i],
                "prob_pioggia_pct": (daily.get("precipitation_probability_max") or [None])[i],
            }
        )

    return {
        "ok": True,
        "citta": f"{resolved_name}, {country}".strip(", "),
        "adesso": {
            "temperatura_c": cur.get("temperature_2m"),
            "percepita_c": cur.get("apparent_temperature"),
            "condizione": _WMO_CODES_IT.get(cur_code, "Variabile"),
            "vento_kmh": cur.get("wind_speed_10m"),
        },
        "previsioni": days,
    }


def check_upcoming_rain(city: str, *, hours_ahead: int = 3, min_prob: int = 60, min_mm: float = 0.3) -> dict[str, Any]:
    """Controlla via Open-Meteo se è prevista pioggia significativa nelle prossime ore."""
    clean_city = city.strip()
    if not clean_city:
        return {"ok": False, "rain_expected": False}

    try:
        with httpx.Client(timeout=12.0) as client:
            geo = client.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": clean_city, "count": 1, "language": "it", "format": "json"},
            )
            geo.raise_for_status()
            results = geo.json().get("results") or []
            if not results:
                return {"ok": False, "rain_expected": False}

            place = results[0]
            resolved_name = place.get("name", clean_city)
            forecast = client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "hourly": "precipitation_probability,precipitation,weather_code",
                    "timezone": "auto",
                    "forecast_hours": max(2, hours_ahead + 1),
                },
            )
            forecast.raise_for_status()
            hourly = forecast.json().get("hourly", {})
    except Exception as exc:
        return {"ok": False, "rain_expected": False, "errore": str(exc)}

    times = hourly.get("time") or []
    probs = hourly.get("precipitation_probability") or []
    precs = hourly.get("precipitation") or []
    codes = hourly.get("weather_code") or []

    # Controlla le prossime 1..hours_ahead ore (salta l'ora corrente indice 0 se già iniziata, oppure includi tutte)
    for i in range(min(len(times), hours_ahead + 1)):
        prob = int(probs[i] or 0) if i < len(probs) else 0
        mm = float(precs[i] or 0.0) if i < len(precs) else 0.0
        code = int(codes[i] or 0) if i < len(codes) else 0
        if prob >= min_prob and (mm >= min_mm or code >= 51):
            hhmm = str(times[i]).split("T")[-1][:5]
            return {
                "ok": True,
                "rain_expected": True,
                "citta": resolved_name,
                "ora": hhmm,
                "prob_pct": prob,
                "mm": round(mm, 1),
                "condizione": _WMO_CODES_IT.get(code, "Pioggia"),
            }

    return {"ok": True, "rain_expected": False, "citta": resolved_name}


def build_weather_tools(ctx: ToolContext) -> list[ToolFunction]:
    """Plugin Meteo & Briefing Mattutino automatico (Open-Meteo, 0€)."""

    def meteo(citta: str = "") -> dict[str, Any]:
        """Controlla il meteo attuale e le previsioni dei prossimi 3 giorni per una città.

        Args:
            citta: Nome della città (es. "Milano", "Roma"). Se vuoto usa la città memorizzata dell'utente.
        """
        chosen = citta.strip()
        if not chosen:
            prefs = ctx.storage.get_preferences(user_id=ctx.user_id)
            chosen = prefs.get("citta", "") or ctx.settings.default_city
        if not chosen:
            return {
                "ok": False,
                "errore": "Non conosco ancora la tua città! Dimmi per quale città vuoi il meteo così me la ricordo.",
            }

        result = fetch_weather_summary(chosen)
        if result.get("ok") and citta.strip():
            # Memorizza la città come preferenza utile per le volte successive
            ctx.storage.set_preference(user_id=ctx.user_id, key="citta", value=chosen)
        return result

    def imposta_briefing_mattutino(
        ora_hhmm: str = "07:30",
        citta: str = "",
        attivo: bool = True,
    ) -> dict[str, Any]:
        """Attiva, modifica o disattiva il briefing mattutino automatico (meteo + impegni del giorno).

        Args:
            ora_hhmm: Orario in formato HH:MM (es. "07:30", "08:00").
            citta: Città per il meteo del briefing (lascia vuoto per usare quella memorizzata).
            attivo: True per attivare il briefing giornaliero, False per disattivarlo.
        """
        chosen_city = citta.strip()
        if not chosen_city:
            prefs = ctx.storage.get_preferences(user_id=ctx.user_id)
            chosen_city = prefs.get("citta", "") or ctx.settings.default_city

        if attivo and not chosen_city:
            return {
                "ok": False,
                "errore": "Dimmi anche la tua città per includere il meteo nel briefing mattutino!",
            }

        clean_time = ora_hhmm.strip()
        if len(clean_time) == 4 and clean_time[1] == ":":
            clean_time = "0" + clean_time
        try:
            hh, mm = clean_time.split(":")
            assert 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59
            clean_time = f"{int(hh):02d}:{int(mm):02d}"
        except Exception:
            return {"ok": False, "errore": f"Orario non valido: '{ora_hhmm}'. Usa il formato HH:MM, es. 07:30."}

        if chosen_city:
            ctx.storage.set_preference(user_id=ctx.user_id, key="citta", value=chosen_city)

        cfg = ctx.storage.upsert_briefing(
            user_id=ctx.user_id,
            channel=ctx.channel,
            city=chosen_city,
            send_time=clean_time,
            enabled=bool(attivo),
        )
        return {
            "ok": True,
            "attivo": cfg.enabled,
            "orario": cfg.send_time,
            "citta": cfg.city,
            "canale": cfg.channel,
        }

    return [meteo, imposta_briefing_mattutino]
