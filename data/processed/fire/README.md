# Processed fire records

**Processing:** `src/data_fire.py` reads the shared CIFFC–Natural Resources Canada
report-version archive documented in
[raw/fire/CIFFC/README.md](../../raw/fire/CIFFC/README.md). Source paths, field names,
output columns, and the large-fire threshold come from `src/config.py`.

Source version IDs are checked against the reviewed resolutions in
`FIRE_EVENT_VERSION_RESOLUTIONS`. Rules verify the original fire ID, observation
timestamp and point before excluding an invalid version or changing its identity.
They exclude 21 source versions, including six versions belonging to four
incompatible earlier recording episodes, and reassign 13 alias/copied-ID versions. These source
versions remain unchanged in the raw CSV. No later coordinate or size is copied
onto an earlier timestamp; when a version is excluded, the next usable version
supplies its own date, size and coordinates.

Versions are then ordered by resolved fire ID and full `record_start` timestamp.
Missing, negative, and non-finite sizes are skipped; published zeros are valid.
Skipping unknown sizes has the same selection result as carrying the previous
known size for comparison and suppressing unchanged values. A leading unknown
does not create a small-fire observation. No NWT snapshot areas or dates are
substituted.

Each resolved history contributes at most two observations:

- First known size below 1,000 ha, with no later recorded large size: one small row.
- First known size at least 1,000 ha: one large row.
- First known size below 1,000 ha, followed by a recorded size at least 1,000 ha:
  the initial small row and the first large row.

The threshold is inclusive. Later updates, decreases, and repeated crossings do
not create extra events. EX versions remain eligible because this output records
first size observations rather than daily active-fire presence. Coordinates come
from each selected version. Exported dates use that version's `status_date`,
interpreted in UTC and reduced to YYYY-MM-DD after selection. Missing status
timestamps raise an error; report dates and `record_start` are never substituted.
Two transitions on the same calendar day retain both rows.

`became_large` is 1 on the initial small observation if the same fire has a
strictly later observation at or above the large-fire threshold; all other rows,
including every large row, have 0. Full `record_start` timestamps determine
version ordering and growth; later source versions can carry revised, equal or
earlier status timestamps. Status dates do not reorder the size history or
establish a verified physical growth date. Intraday archive growth remains eligible.
This retrospective outcome uses the full archive, including observations beyond
the model testing cutoff, and must not be used as a prediction-time input.

Event selection and growth labelling use the full raw archive. Only then are
observations restricted to the configured training/validation start through
testing end: 2020-09-01 to 2026-08-31, inclusive. Earlier initial observations are
not replaced by in-window updates. A later large observation outside the window
can label an in-window small observation without appearing in the output.
Grid assignment and the modelling grid's cell exclusions are deferred to merging.
The source report date is not substituted for the observation date.

**Data:** `ciffc.csv` contains 39,431 observations for 37,406 resolved histories, restricted by status date to
2020-09-01 to 2026-08-31. The first retained event is on 2020-09-02; dates without
an eligible observation create no row. It contains 37,065 initial small observations and 2,366
first-large observations. Both rows are retained for 2,025 histories; 341 have only a
large row within the window, and 35,040 have only a small row. A large-only export
can represent either an initially large fire or a fire first observed small
before the window. `became_large` is 1 for 2,069 small rows and 0 for the other
37,362 rows. Forty-four positive small rows have their selected large observation
outside the status-date export window. For small rows, zero means no subsequent large observation was
recorded in the available archive, not that later growth is impossible. All six
output columns are complete. Unknown initial sizes are skipped until a known
size is available.

Among the 2,025 histories with both observations inside the export window, 348
have different reported coordinates, and 22 change cells on the configured
1-degree grid. Three move beyond immediately adjacent cells, including diagonals;
the largest remaining shift is about 168 km. The remaining source updates are
retained under the policy of preserving valid point-in-time observations. They
are not confirmed physical fire movement, and physical location accuracy remains
unverified where the archive supplies no independent evidence. Growth labels
follow resolved history ID regardless of location changes.

| Column | Definition | Unit/format |
| --- | --- | --- |
| `fire_id` | Reviewed national fire ID; shared by observations linked for growth. | Text |
| `latitude` | Reported fire-point latitude from the selected version. | Decimal degrees north |
| `longitude` | Reported fire-point longitude from the selected version. | Decimal degrees east; west is negative |
| `date` | Calendar date of the selected version's `status_date`; shared by processed events, cleaned/model-input rows and ranking plots. | YYYY-MM-DD, UTC |
| `is_large` | 1 for the first known observation at or above the configured 1,000-ha threshold; 0 for the initial known small observation. | Binary, 0/1 |
| `became_large` | 1 if this small observation is followed by a large observation of the same fire in the archive; 0 otherwise, including all large observations. | Binary, 0/1; retrospective outcome |

Run from the project root:

~~~powershell
.venv/Scripts/python.exe run_pipeline.py preprocess --only fire
~~~

**Legacy data:** `cwfis.csv` is the retained 53,156-row, six-column CWFIS/NWT
artifact used by existing cleaned data, selected inputs, and fitted models.
The fire preprocessing command now writes only `ciffc.csv`. It does not regenerate
the legacy file or downstream datasets. The default merge/model stages still use
that legacy schema. `run_pipeline.py merge --source ciffc` separately creates the
conditional first-small growth cohort under `data/clean/ciffc/`; selected inputs
and fitted models remain separate from that data preparation step.


**Review of the 42 grid-changing histories (2026-12-07):**

The review compares every version of the 42 original IDs, source point geometry,
agency IDs, report/status dates, size trajectories, exact-position peers,
cross-year records and the local NWT reference. Geometry generally corroborates
the published point, so projecting the WKT does not resolve the discrepancies.

Twenty histories require explicit version/identity repairs; 22 retain their
published location updates. Rules apply to source version IDs rather than a
distance heuristic. They never substitute a later coordinate for an earlier
observation. Four incompatible earlier recording episodes are excluded at the
user's request. Their six source versions previously produced four observations
with derived episode IDs; those observations are now omitted and no derived IDs
are produced. The later coherent episodes retain their original national IDs,
without unsupported growth links to the excluded episodes.

The three preserved updates spanning more than one cell are `2022_NT_SS043-22`,
`2022_NT_SS038-22` and `2026_QC_225`. Their exact physical location histories
remain unverified; they are retained as source observations under the requested
point-in-time policy, rather than declared proven errors or forced into one cell.

Four reviewed histories have a large estimate later revised below 1,000 ha:
`2023_SK_23LA-BED`, `2023_QC_363`, `2024_QC_173` and
`2024_MB_MB-NO154`. Their observed threshold crossings remain eligible because
the target is first recorded large size, not independently verified final area.

The SS050 pre-discovery discrepancy is also corroborated by the
[official NWT incident page](https://www.gov.nt.ca/ecc/services/wildfire-update/fr/fire/ss050-26)
and the unchanged [local NWT reference](../../raw/fire/NWT/README.md).

| Original fire ID | Original shift (km) | Disposition | Evidence and handling |
| --- | ---: | --- | --- |
| `2025_MB_MB-NO002` | 2725.36 | Exclude initial version | First point is far outside Manitoba; one hour later the same 40-ha report appears at a Manitoba point. Retain that next version's timestamp and coordinates. |
| `2023_QC_628` | 828.14 | Exclude earlier episode | July 11 northern 200-ha report is replaced by a July 22 report 828 km away, initially 10 ha. Exclude the earlier episode; retain the later history under the original ID. |
| `2023_SK_23LA-BED` | 820.60 | Exclude initial version | Initial Regina-area point is shared by several unrelated Saskatchewan IDs. Two hours later the same 0-ha report has the sustained northern location. |
| `2024_QC_196` | 600.88 | Resolve copied ID | The initial point, report timestamp, cause and status copy QC_195. Reassign that version to 2024_QC_195; QC_196 starts at its own 7-ha observation. |
| `2023_NT_ZF052-23` | 557.34 | Exclude initial version | Isolated 60.9192 latitude becomes 65.9192 two hours later with the same 350-ha size and report timestamp; sustained history uses the corrected point. |
| `2026_SK_26LA-BUDD` | 556.36 | Exclude initial version | Isolated latitude 50.067 becomes 55.0667 one hour later, with the same 0.8-ha size and incident report. Do not relocate the earlier version. |
| `2024_MB_MB-NO154` | 407.77 | Exclude earlier episode | The 200-ha July 18 report and the later July 30/August report are 408 km apart. Exclude the former; the latter is already large at its first usable observation. |
| `2024_QC_173` | 373.38 | Exclude earlier episode | June 6 record is marked EX before a July 2 report appears 373 km away. Exclude the June history; later growth belongs to the July episode. |
| `2026_MB_MB-NO114` | 289.83 | Exclude initial version | The isolated longitude -93.6367 becomes -98.6367 with the same 10-ha report. Retain the next day's source observation; do not backdate its corrected point. |
| `2024_PC_2024WB12` | 230.94 | Exclude preseason versions | March 0/1-ha versions copy the point of 2023WB23, whose prior-year area was already 13,934 ha. The coherent 2024WB12 history starts with 4 ha in May. |
| `2025_NT_SS036-25` | 222.87 | Exclude initial version | The isolated 62.65 latitude is inconsistent with the later sustained 60.6501 point. Its unusable small observation is excluded; the first usable version is already large. |
| `2023_MB_MB-EA055` | 222.62 | Exclude initial version | Latitude changes by exactly 2 degrees, from 55.2792 to 53.2792, two hours later. The unchanged report identity and sustained later sequence support excluding the initial point. |
| `2025_ON_KEN_FIRE_032` | 186.13 | Exclude earlier episode | A May 24 human-caused 0.2-ha report is replaced by a new May 29 report 186 km away. Exclude the former; later growth starts from the 600-ha observation. |
| `2026_NT_SS050-26` | 174.62 | Exclude misattributed version | July 20 version predates SS050's July 30 discovery in the NWT reference and lies near SS042. Exclude it without guessing a replacement ID; SS050 starts at its August 1 observation. |
| `2022_NT_SS043-22` | 167.83 | Keep PIT update | Same agency ID, report date and 500-ha size before/after the July 12 longitude update. No independent identity mismatch is established; retain both published points. |
| `2026_QC_225` | 148.05 | Keep PIT update | The archive revises the preliminary zero-area point and report time before growth. No exact copied ID or independent contradictory identity is established; preserve the observed update. |
| `2022_PC_2022BA33` | 146.93 | Resolve copied ID | Initial 0.1-ha point, report date, natural cause and BH status match BA34, while BA33's coherent history is human-caused at another point. Reassign the initial version to 2022_PC_2022BA34. |
| `2022_NT_SS038-22` | 116.79 | Keep PIT update | Same agency ID, report date and 130-ha size across the July 12 location update. The archive alone does not establish an alternative identity or prove which point is physically exact. |
| `2023_PC_2023WAFU0` | 115.34 | Resolve shared alias | All 11 versions alternate between the exact point, size and report timestamp later published as WAFU1 or WAFU2. Map them to those existing IDs, preserving their earlier observation times. |
| `2022_NT_FS028-22` | 100.90 | Exclude initial version | Initial latitude 62.444 becomes 63.444 later that day with the same 0.5-ha report. Subsequent within-cell refinements remain as observed. |
| `2021_MB_MB-WE029` | 64.92 | Exclude initial version | First longitude -101.907 becomes -100.907 three hours later with the same 1-ha report. The subsequent sustained source history supplies the usable initial event. |
| `2026_NT_FS009-26` | 58.72 | Keep PIT update | Same incident ID and report timestamp across the 0.2-ha location update; the local NWT reference corroborates the later starting point. Preserve the earlier reported approximation under the PIT policy. |
| `2024_MB_MB-NO113` | 54.29 | Keep PIT update | Same 50-ha size and report identity across a location refinement, followed by a coherent growth sequence. No copied or shared ID is established. |
| `2023_YT_2023DA024` | 52.19 | Keep PIT update | Point is revised four hours after the initial zero-area report; agency ID, report date and cause remain coherent. Preserve both reported locations. |
| `2026_NT_ZF012-26` | 46.21 | Exclude initial version | Longitude changes by exactly one degree with the same 105-ha report one hour later. The local NWT starting coordinates corroborate the later longitude. |
| `2022_NT_VQ003-22` | 43.71 | Keep PIT update | Same incident ID, report date and 350-ha size across the point update; no evidence of a second incident or copied identity. |
| `2022_NT_SS040-22` | 42.28 | Keep PIT update | Same incident ID, July 7 report and 900-ha size across the July 12 point update. Retain as recorded rather than imposing a fixed incident point. |
| `2022_SK_22BN-DIGBEE` | 39.39 | Keep PIT update | Same incident ID, cause, report date and 2-ha size across the location update before growth; no identity contradiction. |
| `2023_QC_363` | 35.32 | Keep PIT update | Same report timestamp and 20.3-ha size across the initial point refinement. The later 1,300.1-ha estimate was revised downward, but remains an observed crossing under the chosen target definition. |
| `2024_PC_2024WB3` | 34.77 | Exclude preseason versions | March 0/1-ha versions copy the point of 2023WB14, already recorded at 83,116 ha. The coherent 2024WB3 history begins at the April 23 point with 5 ha. |
| `2021_BC_2021-R91496` | 29.66 | Keep PIT update | One early preliminary point is refined before most growth updates. Agency ID and the source sequence stay coherent; preserve the public point at each observation. |
| `2024_YT_2024MA011` | 19.96 | Keep PIT update | Same 3-ha report and timestamp across the first refinement; a stable subsequent sequence supports one incident without requiring a location overwrite. |
| `2026_NT_VQ001-26` | 17.65 | Keep PIT update | Progressive size and location updates move across a grid edge. The NWT reference corroborates the later point; retain the earlier observed points rather than backfilling it. |
| `2025_BC_2025-G90220` | 17.52 | Keep PIT update | A coherent 0.5-ha report is refined across the 59-degree latitude edge. No identity/date contradiction; retain both points. |
| `2023_BC_2023-G80220` | 12.38 | Keep PIT update | Same incident ID and report timestamp; size rises from 200 to 900 ha as the point crosses a longitude edge. Keep the observed progression. |
| `2022_BC_2022-V11746` | 4.53 | Keep PIT update | A 400-ha report retains its area while its point is refined across the 49-degree latitude edge. Preserve the source update. |
| `2023_BC_2023-G90288` | 4.02 | Keep PIT update | The 113-ha report moves across a longitude edge before large growth, with unchanged report identity. No shared-ID evidence. |
| `2025_BC_2025-C50627` | 3.39 | Keep PIT update | Initial point is refined within kilometres across a latitude edge. The report timestamp stays fixed; the cause revision does not establish a separate incident. |
| `2026_QC_300` | 1.86 | Keep PIT update | The 79.1-ha report retains its size while the point moves about 1.9 km across the longitude edge. Preserve both observations. |
| `2022_NT_ZF027-22` | 1.54 | Keep PIT update | Progressive size updates and a roughly 1.5-km point refinement cross a longitude edge; identity remains coherent. |
| `2023_BC_2023-G80280` | 1.43 | Keep PIT update | Early zero-area report is refined about 1.4 km across a longitude edge before rapid growth. Small report-time/cause corrections do not prove a different incident. |
| `2026_QC_275` | 0.72 | Keep PIT update | A roughly 0.7-km point refinement crosses a longitude edge after a report-date correction. The 0.1-ha initial size and agency identity remain consistent. |
