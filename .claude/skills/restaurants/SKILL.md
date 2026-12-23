---
name: find-restaurants
description: Find restaurants and dining options for a travel destination. Use when the user asks about restaurants, places to eat, dining, cafes, food recommendations, or local cuisine.
metadata:
  author: narangwa
  version: "0.1.0"
---

# Find Restaurants

Search for restaurants and dining options using browser automation.

## When to Use

Activate when the user asks about:
- Restaurants or places to eat
- Dining recommendations
- Local food and cuisine
- Cafes, bars, or specific food types
- Best restaurants in a destination

## Plan Integration

When invoked as part of a travel plan (from `plan-trip` skill):
1. Read the active plan's `trip-data.json` to get `destination`, `preferences.food`, and `hotels.selected` location
2. Prioritize restaurants near the selected hotel or planned attractions
3. Do not re-ask for details already in the JSON
4. After finding results, append to the `restaurants` array in `trip-data.json`

When invoked standalone (no active plan), proceed with the clarify step below.

## Workflow

### 1. Clarify the Search

Determine from the user's message or the active plan (ask only if unclear):
- **Destination** — city or specific neighborhood
- **Cuisine** — Italian, Japanese, local, vegetarian, etc.
- **Budget** — cheap eats, mid-range, fine dining
- **Meal** — breakfast, lunch, dinner, brunch
- **Dietary needs** — vegetarian, vegan, gluten-free, halal, kosher

### 2. Search for Restaurants

**Order: api-anything first, Selenium Grid for what it doesn't cover, Playwright MCP last.** See
`../_api_anything.md`.

- **Candidates fast:** `google-maps searchPlaces "query={cuisine} restaurants {destination}"` returns ~20
  places with Google rating and review count, no browser. Use it to build the candidate list. (The
  Google Places API via `GOOGLE_API_KEY` is the official alternative, with hours and price level.)
- **Yelp is still the bar** (the household rule is Yelp 4.0+ on the business page), and api-anything
  doesn't cover Yelp — confirm each shortlisted place on Yelp through the Grid. If Yelp CAPTCHAs the
  Grid, say so and fall back to Google ratings, labelled as such.
- A restaurant's menu: `chownow getPublicMenu` if it orders through ChowNow; otherwise the Grid.

**Yelp via the Grid:** use scripts in `scripts/` (`search_yelp.py --cuisine Indian Peruvian Mexican` runs
the cuisines in parallel across the grids), connecting through `create_driver()` in
`../_selenium.py` (reads `SELENIUM_GRID_URL`; never hardcode a grid address). Fall back to Playwright
MCP only if the Grid is unavailable.

**Yelp search URL:**
```
https://www.yelp.com/search?find_desc=Restaurants&find_loc={destination}&sortby=rating
```
For specific cuisines:
```
https://www.yelp.com/search?find_desc={cuisine}+Restaurants&find_loc={destination}&sortby=rating
```
For family-friendly:
```
https://www.yelp.com/search?find_desc=Restaurants&find_loc={destination}&sortby=rating&attrs=GoodForKids
```

**Google Maps approach (supplementary — hours, popular times):**
```
https://www.google.com/maps/search/restaurants+in+{destination}
```

**Steps (Selenium Grid):**
1. Connect with `create_driver()` (Chrome on the Grid)
2. Navigate to Yelp search URL
3. Extract restaurant data — name, rating, review count, cuisine, price level, neighborhood, review snippets
4. Optionally navigate to Google Maps for hours, popular times, menu links
5. For a specific restaurant, navigate to its Yelp page for detailed reviews
6. `driver.quit()` when done

**Fallback (Playwright MCP):**
1. `browser_navigate` to the Yelp search URL
2. `browser_snapshot` to read results
3. Extract restaurant data
4. `browser_close` when done

### 3. Present Results

**Always present results in a markdown table** for easy scanning:

```markdown
| # | Name | Cuisine | Price | Rating | Reviews | Neighborhood | Best for | Link |
|---|------|---------|-------|--------|---------|-------------|----------|------|
| 1 | **Red Iguana** | Mexican | $$ | 4.5 | 2,100 | North Temple | family dinner | [Yelp](url) |
```

Group into separate tables by category if the user hasn't specified (e.g., "Fine Dining", "Local Favorites", "Casual & Budget-Friendly").

After the table, add a brief **Highlights** section with 1-line notes on standout dishes or tips for the top 3-4 picks.

### 3b. Update Plan Files

When part of an active plan:
1. Update `trip-data.json` — append to the `restaurants` array
2. Update `trip-plan.html` — regenerate the Food Guide section with the new restaurants, grouped by cuisine, every restaurant name linked to its Yelp page

### 4. Follow-up

Offer to:
- Get the full menu or prices for a specific restaurant
- Find restaurants near their hotel or a specific attraction
- Search for a different cuisine or price range
- Check reservation availability

## Reference Sites

See `references/sites.md` for site-specific navigation patterns and selectors.
