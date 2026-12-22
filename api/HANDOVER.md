# Dhaka forecast: handover

Status on 22 Dec 2026: built and tested on one Mac. The API is not deployed, and the page change is not merged.

## What is here
- `api/`: the Cloudflare Worker `dhaka-air`. See `api/README.md`.
- `index.html`: a new `#forecast` section, "Dhaka's next three days, corrected". It stays hidden unless the API answers.

## Why
The page's CAMS figures read far too low for Dhaka. Against the archived US Embassy monitor (OpenAQ location 8415), on two periods the model had not seen, the typical error in daily PM2.5 was 53 to 68 µg/m³ for CAMS and 21 to 24 for this model. The daily category was right on 18 to 29% of days for CAMS and 71 to 74% for this model.

## Next steps, in order
1. Deploy the Worker, with the owner's approval, on a custom domain such as a subdomain of airhackathon.com. Do not commit or publish the account's default Worker address. Then set `API` in the forecast script in `index.html` and add the same address to the CSP `connect-src`. While `API` is empty the section stays hidden.
2. Check `/v1/dhaka` on the deployed address, then merge the page. Pushing to `main` publishes the site.
3. Decide what to do about the other Dhaka figures on the page (live air, breath counter, 48 hours), which still use uncorrected CAMS.
4. Find a live ground monitor. The embassy archive ends in March 2025, so accuracy since then is unchecked.

## Limits
- Dhaka only. Do not apply the correction to the other places on the page.
- Tested on short-range forecasts. Days two and three will be less accurate.
- Still reads about 12 to 14 µg/m³ low on average.
- Open-Meteo's free service is for non-commercial use. Check this if the event takes paid sponsors.
