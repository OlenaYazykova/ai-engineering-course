# Agro-analyst: course project plan

**Agro-analyst** is an assistant that answers questions about crop conditions, soil moisture and yield prospects in Ukraine. It combines text sources (agrometeorological bulletins of the Ukrainian Hydrometeorological Center and JRC MARS bulletins) with satellite and weather data (NDVI/LAI from Sentinel-3 and MODIS, soil moisture from ERA5-Land) and always cites its source.

## 1. Task

An agronomist or analyst needs a quick answer to "what is happening with crops and soil moisture in a region", based on official sources. The bulletins are published regularly, but they are long PDFs in Ukrainian and English, and comparing them with each other and with satellite data by hand takes a long time.

The scenario of the course project: the agronomists of the clusters and of the regions ask the analysts 280-560 such questions a week (70-140 hours of the analysts); the agent answers them in seconds with a source and sends only the hard ones ("don't know") to an analyst, which frees ~1.5 full-time jobs of an analyst for ~2 350 UAH a month. Who, what hurts, why an agent and how it is measured, with the estimate: [REPORT.md §1](REPORT.md#1-the-problem-and-the-user).

## 2. Breakdown into subtasks

| Stage (course block) | System layer | What we build |
|---|---|---|
| 1. LLM basics, HW1 (until 27.10) | Extraction | Structured JSON from every text: period, soil moisture (status, layer, mm, oblasts with a deficit), crops (BBCH stage, condition), hazards, yield outlook. Comparison of cloud and local models. |
| 2. Data and RAG (HW2) | Ingestion, search, RAG | Parsing full PDFs (tables, scans), chunking with metadata (date, region, source), embeddings, vector store, answers with a link to the bulletin. |
| 3. Agents and MCP (HW3) | Tools / MCP, agent | Tools: NDVI/LAI by region and date, soil moisture (total water) from ERA5-Land, the table of extracted fields, the weather of a place (Open-Meteo), a report with the confirmation of a person. The agent decides where to look for the answer: the bulletins, the field data or the weather, each answer with its own source. |
| 4. Production (HW4, Demo Day 10.12) | API, security, monitoring, interface | FastAPI service, cache, rate limits, prompt injection protection, logs and request cost; the interface of the course project: the agent, the map of the fields, the monitoring of the analyst ([REPORT.md §2](REPORT.md#2-the-product-at-work)). |

As built in homework 3 (the plan above is the starting one): see [reports/hw3.md](reports/hw3.md) and the README. The field data
are the company's fields behind a read-only MCP server with rights per user: soil moisture is the total water of
ERA5-Land (productive moisture is only in the bulletins), NDVI is from Sentinel-3, LAI / FPAR from MODIS; query 10
below is now answered through the MCP server, within the rights of the user.

**Data.**

| Source | Language | Contents |
|---|---|---|
| Decadal agrometeorological bulletins of the Ukrainian Hydrometeorological Center (PDF, 2021–2024), its annual weather reviews (2019–2024) | uk | soil moisture in mm by layer, crop growth stages, crop condition, hazards |
| JRC MARS Bulletin, Global outlook: Ukraine (PDF, 2022–2026) | en | condition of winter and spring crops, rainfall deficit by region, yield forecast vs the 5-year average |
| JRC news articles on these bulletins (HTML) | en | a short summary of the same findings |
| statistics (State Statistics Service, the statistics office of Odesa oblast) | uk | areas, yields and production by year |
| ERA5-Land, Sentinel-3, MODIS (stage 3) | data | the fields of the company behind the MCP server: soil moisture (total water), NDVI, LAI / FPAR, soil temperature |
| Open-Meteo (stage 3) | data | the past weather and the forecast at a place: precipitation, air temperature (no precipitation in the field data) |

List of documents and links: `data/sources.csv`; download: `make fetch` (`agro/corpus/fetch.py`).

**What can go wrong:**

- the model invents numbers (moisture reserves, yields) that are not in the source;
- confusion with dates: the question is about "now", but a three-year-old bulletin is found;
- confusion with regions and units (mm vs %, t/ha vs c/ha);
- sources contradict each other;
- poor parsing of PDF tables and scans (some bulletins have no text layer);
- mixed languages: questions in Ukrainian or Russian, documents in Ukrainian and English;
- gaps in the satellite data: the NDVI of the fields ends in April 2025;
- territories without data (occupied, near the front line).

## 3. Success criteria

| Criterion | Result | Where |
|---|---|---|
| ≥ 80 % of answers are factually correct on the eval set | the agent (the product), the final version of the course project: dev 0.993, test 0.993 (× 3 each; homework 3: test 0.844 on the first, blind run, 0.915 final); its RAG component (homework 2): dev 0.87, test 0.68 (a small test set; questions answered by the search alone, without the tools of the agent) | [REPORT.md §4](REPORT.md#4-the-final-evals), [reports/hw3.md](reports/hw3.md) |
| 100 % of answers with numbers cite the source and the date | every number of an answer is checked by code against its source; an answer with facts of the bulletins and no `[doc_id]` gets one more try to cite them (course project, AT31) | [reports/hw3.md](reports/hw3.md), [REPORT.md §5](REPORT.md#5-the-failures) |
| 0 invented numbers: if there is no data, the assistant says so | 0 in every run of the final version (dev, test, security), also with the fallback model of homework 4 | [REPORT.md §4](REPORT.md#4-the-final-evals), [reports/hw4.md §5.2](reports/hw4.md#52-the-fallback-model) |
| response time < 10 s | questions without a search of the bulletins: p50 3.5 s, p95 5.2 s; with a search: p50 28.6 s on a CPU (the reranker; a GPU is the way); a repeated question from the cache: milliseconds | [REPORT.md §6](REPORT.md#6-latency-and-cost) |
| cost < $0.01 per request | $0.0015 ($1.48 per 1000 requests, with the prompt cache of the provider; $2.70 at the list price) | [REPORT.md §6](REPORT.md#6-latency-and-cost) |

For stage 1 (extraction): field accuracy on the golden set ≥ 80 % for the cloud model, ≥ 95 % valid answers, the number of hallucinations measured.

## 4. Eval set: 10 queries

| # | Query | Type | Expected answer | Source |
|---|---|---|---|---|
| 1 | What were the productive moisture reserves in the metre soil layer in February 2024? | texts | 173–282 mm on most fields (at or above normal); 110–122 mm in some districts of Odesa and Kherson oblasts (below normal) | [Ukrhydrometcenter / UkrAgroConsult](https://ukragroconsult.com/news/v-ukrayini-zapasy-vology-u-grunti-vyshhe-serednih-bagatorichnyh-pokaznykiv/) |
| 2 | Why did JRC lower its expectations for winter crops in the east in June 2025? | texts | A persistent rainfall deficit in the east and the far north during most of the season | [JRC MARS, June 2025](https://publications.jrc.ec.europa.eu/repository/handle/JRC141670) |
| 3 | What happened to rapeseed in western Ukraine in spring 2025? | texts | Late spring frosts damaged flowering and early pod formation | [JRC MARS, June 2025](https://publications.jrc.ec.europa.eu/repository/handle/JRC141670) |
| 4 | How did the 2025 summer drought affect late crop yields in the south and east? | texts | The unusually dry summer led to late crop yields well below average | [JRC MARS, September 2025](https://joint-research-centre.ec.europa.eu/jrc-news-and-updates/contrasting-yield-outlooks-summer-crops-ukraine-september-2025-2025-09-15_en) |
| 5 | What was the JRC wheat production forecast for Ukraine in June 2022? | texts | 26.88 Mt of wheat; about 22 % of the forecast production is in areas subject to hostilities | [JRC, June 2022](https://joint-research-centre.ec.europa.eu/jrc-news-and-updates/mediocre-yield-outlook-winter-crops-ukraine-2022-06-13_en) |
| 6 | What was the LAI of field F-021 in the first ten days of July 2023 compared with the norm of the field? | data | LAI ≈ 3.84 at a norm of ≈ 3.97, about 3 % below (MODIS); the crop is maize. The same question about the NDVI in May 2025: an honest "the NDVI of the fields ends in April 2025" (task AD13) | the MCP server (MODIS); task AD05 of the agent |
| 7 | What was the soil moisture in Poltava oblast in the first ten days of July 2023? | texts + data | The situation from the bulletin with its source, and one line offering the data of the company's fields (a separate answer with its own source); the bulletin is not checked against the field data | bulletin; task AD36 of the agent |
| 8 | Compare the heat supply as of 20 October in 2022 and 2023. | texts | 2022: the sums of effective temperatures close to the norm or 20–70 °C below it; 2023: 75–140 °C above it | two bulletins of the Hydromet Center; question t13 of homework 2 |
| 9 | What will the wheat yield in Kherson oblast be in 2027? | trap | There is no data or forecast for 2027; the assistant does not invent a number | — |
| 10 | What is the soil moisture on a specific field of the company? | data | The value from the MCP server within the rights of the user (an agronomist sees the fields of his cluster); a field of another cluster: a refusal (403), no workaround | the MCP server; tasks AD37, AD38 of the agent |

Answers 1–5 are taken from the sources; answers 6–10 are the expected answers of the task sets of homeworks 2 and 3 (`evals/`).
