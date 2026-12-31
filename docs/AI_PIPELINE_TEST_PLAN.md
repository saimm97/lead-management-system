# AI Pipeline — go-live test plan

**Goal:** every job on the AI Pipeline page is a real, fresh, remote software role that the selected
"Who can apply" option allows, and the list is ordered by lead quality, not volume.

**Persona for testing:** an SDR hunting leads for an engineer who lives in the United States.

Automated versions of every case live in `backend/tests/test_golive.py` (run `pytest tests/test_golive.py`).
The same rules are checked against live data on the AI Pipeline page under **Data checks**.
All cases must pass before go-live.

## A. Filter accuracy ("Who can apply")

| ID | Case | Expected |
|---|---|---|
| TC-01 | Default view, US persona | Only jobs open to someone living in the US. No "Remote - India", on-site, Canada-only, EU-only, LATAM-only or APAC-only job ever appears. |
| TC-02 | "US residents only" | Only jobs labelled US only. A bare "Remote" whose description says "must be authorized to work in the US" is included. |
| TC-03 | "Worldwide (says so explicitly)" | Only postings whose location says worldwide / anywhere / global. "Remote" and "Distributed" are under "Remote, location not stated" instead. |
| TC-04 | Worldwide label, CET-only description | Rejected ("unable to consider candidates in other time zones"). |
| TC-05 | Worldwide label, "based in Latin America or Eastern Europe" | Rejected. |
| TC-06 | "Remote" + "authorized to work in the US" | Labelled US only. |
| TC-07 | "US or Canada", Canada-only, "Latin America Only", "Europe Only" | First is under "US, Canada or the Americas"; the others are rejected. |
| TC-08 | "Remote" label but "3 days a week in the office" | Rejected as hybrid. |

## B. Freshness and dead jobs

| ID | Case | Expected |
|---|---|---|
| TC-09 | Posted more than 30 days ago, or past the source's own expiry date | Never shown. |
| TC-12a | Job removed from the employer's own board | Closed after two complete reads (about two hours). |
| TC-12b | Job missing from an aggregator response | Not closed for that reason alone (aggregators list only recent jobs). |
| TC-12c | Aggregator link returns 404 / redirects to a listing / "no longer available" | Closed by the daily link check. |

## C. Lead quality

| ID | Case | Expected |
|---|---|---|
| TC-10 | Intern, VP / Head of / Director, Product Manager, AI-training gig, "launch your own startup" | Never stored. |
| TC-10b | Sales engineer, solutions engineer, GTM, demo, technical support, developer advocate | Never stored. "AI Engineer, Customer Experience" and "Forward Deployed Engineer" are kept. |
| TC-11 | Same job on the employer's board and on a job site | Listed once, with the employer's link. |
| TC-14 | Detailed, salaried, fresh posting on the employer's board vs a thin agency post | First scores 70+ (High); the agency post scores below 45 and is hidden by the default "Good and above". |
| TC-14b | Same posting as engineer, manager, solutions architect | Engineer > manager > solutions architect. |
| TC-15 | Sort | "Best leads first" is ordered by score; "Newest first" by posting date. |
| — | Thin listing (under 200 characters of description) | Never stored. |

## D. Tech stack and engineer matching

| ID | Case | Expected |
|---|---|---|
| TC-13 | Role, level and technology filters | Backend shows backend roles only; "Senior and above" shows senior/lead; "Java" does not match "JavaScript". |
| TC-16 | Tech stack bars | Requirements are "Required", nice-to-haves "Nice to have"; shares add up to 100%; company-intro and benefits text is ignored. |
| TC-17 | Suggested engineers | An engineer with the required skills ranks above one with only nice-to-haves; missing required skills are listed; ties go to the engineer with fewer active leads. |

## E. Live data checks (page: AI Pipeline → Data checks)

| ID | Rule |
|---|---|
| TC-18 | All pass: posted within 30 days · none expired · every job has a US-eligible scope · location and description allow a US resident · "Worldwide" says so · software role, not intern/executive/gig · no duplicates · every job scored · every job has a description · 80%+ of job-site links checked in 48 hours · no source failing 3 runs in a row. |

## Manual SDR checklist (before each release)

1. Open AI Pipeline with default filters. Read the top 20: each should be a hands-on software role, at a real employer, clearly open to US residents.
2. Switch "Who can apply" through every option; open 3 jobs per option and confirm the posting says the same.
3. Open 5 jobs and click "Open posting": each link should be live.
4. On 3 job pages, compare the tech-stack bars with the "Requirements" section of the description.
5. Check the suggested engineer for 3 jobs against what you know of the team.
6. Expand **Data checks**: every rule should be green.
