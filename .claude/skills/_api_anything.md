# api-anything: first stop for site lookups

[api-anything](https://github.com/goodnight000/api-anything) turns sites without public APIs into
JSON reads. **Try it first for anything it covers; fall back to the Selenium Grid
(`_selenium.create_driver()`) when the op doesn't exist, fails, or can't answer the question**
(e.g. it can't filter by amenities, or only searches one adult).

Call it through the wrapper, never raw `npx`, so the version stays pinned and nothing is sent to
the shared public catalog:

```bash
python3.13 .claude/skills/_api_anything.py <site> <op> key=value ...
```
```python
import sys; sys.path.insert(0, ".claude/skills")
from _api_anything import call, airbnb_room_id, airbnb_url
res = call("kayak", "getRoutePrices", {"origin": "Seattle-SEA", "destination": "Kona-KOA"})
```

Every result has `ok`. When it's false, `class` says why (`drift` = the site changed and the auto-heal
failed, `auth` = needs a login, `rate` = rate-limited, `input` = bad args or nothing to show,
`wrapper` = the CLI didn't run). **Don't loop on a failure** — note it and use the Grid. Don't run
`api-anything login` / `add` / `heal` unless the user asks: they import cookies or re-learn ops.

## Which op for what

Status = last live check from a cloud session. Update it here when an op starts or stops working.

### Flights
| Need | Op | Status | Notes |
|---|---|---|---|
| Is this fare good for the month? | `kayak getRoutePrices origin=Seattle-SEA destination=Kona-KOA` (or `Honolulu-HNL`) | ✅ 2026-12-23 | 12 monthly **median round-trip fares per person** from Kayak's last 12 months (all airlines/stops — a nonstop usually costs more). Route slugs: `City-IATA`, as in Kayak `/flight-routes/` URLs |
| Featured deals on a route | `kayak getRouteDeals` | ❌ 2026-12-23 `auth` (login page) | Use `kiwi getRouteDeals` or the Grid |
| Kiwi.com featured fares | `kiwi getRouteDeals origin=seattle-washington-united-states destination=honolulu-hawaii-united-states` | ✅ 2026-12-23 | 12 fares Kiwi picks itself (one-ways and 2–3-day round trips, all in the next few weeks), priced in **GBP** from our cloud IP, each with a search link. A "how cheap can it get" signal only — not your dates or your family |
| Cheapest date in a window | `google-flights priceCalendar origin=SEA destination=KOA start=… end=…` | ❌ 2026-12-23 `drift`, then `blocked` (Google reCAPTCHA, HTTP 429, from the cloud IP) | One-way, 1 adult. When it works: shortlist dates here, then price the family on Kayak |
| Flights for one date | `google-flights search` / `top` | ❌ 2026-12-23 `blocked` (same reCAPTCHA) | **One-way, 1 adult, economy only.** Fine for a quick look; family round-trip prices still come from Kayak via the Grid |
| **Family round-trip prices for exact dates** | — | not covered | **Grid** (`flights/scripts/search_kayak.py`). Kayak's `/flights/` pages CAPTCHA plain HTTP. Price tracking stays on CDIO |

### Lodging
| Need | Op | Status | Notes |
|---|---|---|---|
| Airbnb stays for dates | `airbnb search "loc=Kailua-Kona, HI" checkin=… checkout=… adults=N` | ✅ 2026-12-23, <1 s | First page (~18 stays): `id`, `name`, 7-night total `price`, `rating` "4.99 (202)". **Adults only** — pass adults + older kids; note it in the answer. Turn `id` into a link with `airbnb_url()` |
| One listing's details | `airbnb getListing id=<room id>` | untested | Public structured data and photos. No reviews, calendar or quote |
| Hotels | `booking searchHotels destination=… checkin=… checkout=… adults=N`, `getHotel`, `getRooms` | untested | Starts in a browser (WAF challenge), ~8–20 s. Ratings out of 10 |
| Hotels list, no dates | `trip listHotels destination=…` | untested | |
| **Must-have filters** (A/C, free parking, two real beds, cancellation date, host) | — | not covered | **Grid** on the listing page, for the shortlist only |

### Places, food, things to do
| Need | Op | Status | Notes |
|---|---|---|---|
| Find places with ratings | `google-maps searchPlaces "query=halal restaurants Kailua-Kona HI"` | untested | 20 results, Google rating + review count. The Google Places API (`GOOGLE_API_KEY`) is the official alternative |
| **Yelp ratings** (the user's 4.0+ bar) | — | not covered | **Grid** (Yelp may CAPTCHA it; see CLAUDE.md) |
| Destination guide (see, do, eat, get around) | `wikivoyage getSummary title=…`, `getSections title=…`, `searchDestinations q=…` | untested | Good background for attractions and tips |
| Events during the trip | `eventbrite listFeaturedEvents city=…`, `ticketmaster searchEvents q=…` | untested | |
| Public holidays at the destination | `timeanddate getHolidays country=… year=…` | untested | Crowds and closures |

### Weather, routes, money
| Need | Op | Status | Notes |
|---|---|---|---|
| US forecast (incl. Hawaii) | `weathergov getForecast lat=… lon=…`, `getHourly` | untested | Official NWS; ~7 days out only. Open-Meteo for anything else |
| Non-US current/hourly weather | `yandex getWeather city=…`, `hourlyForecast` | untested | |
| Drive time between coordinates | `openstreetmap getCarRoute fromLat=… fromLon=… toLat=… toLon=…` | untested | No traffic. Prefer Google Routes (`GOOGLE_API_KEY`) with tolls avoided |
| Exchange rates | `ecb getRates`, `getCurrencyHistory currency=…` | untested | Euro reference rates |

Other sites it covers (shopping, news, media, jobs, dev tools) are listed in its `sites/` folder; use
them the same way if a trip needs one.
