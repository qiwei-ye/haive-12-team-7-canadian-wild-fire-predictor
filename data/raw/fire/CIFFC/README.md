**File name:** `ciffc_timeseries_2020_2026.csv`

**File source:** Shared Canadian Interagency Forest Fire Centre (CIFFC)–Natural Resources Canada (NRCan) national fire data, coordinated through the [Data Integration Project](https://cwfis.cfs.nrcan.gc.ca/downloads/activefires/activefires_metadata_NAP_ISO_19115_2003_EN.pdf). Historical report versions use the [Canadian Wildland Fire Information Framework GeoServer](https://geoserver.cwfif.nrcan.gc.ca/geoserver/wfs) layer `public:cwfif_national_reportedfires`.

**File purpose:** Provide 188,045 historical report versions for 41,511 national fire identifiers, retaining reported size, location, status, and validity timestamps for point-in-time analysis. Each row is a version of a fire record; identifiers repeat across versions. Original values and missing-value codes are retained. The time horizon describes `record_start`; report dates and validity interval ends may lie outside this range.

**Time horizon:** 2020-04-09 to 2026-12-03

**Grid resolution:** not applicable

| Variable | Definition | Unit/format |
| --- | --- | --- |
| `FID` | Feature identifier returned by the WFS service. | Text |
| `id` | Internal source identifier for a report version. | Integer |
| `agency_code` | Source agency for the fire record. | Province or territory code, or `PC` for Parks Canada |
| `region_code` | Source agency's fire region code. | Text; blank if unavailable |
| `national_fire_id` | National identifier for the fire, repeated across its report versions. | Text |
| `agency_fire_id` | Fire identifier assigned by the source agency. | Text |
| `national_fire_cause` | National fire-cause classification. | Source code; `H`: human, `N`: natural, `U`: unknown |
| `fire_type_ics` | Source incident-type classification. | Integer code; `-1` if unavailable |
| `severity_nearest_dsr` | Source nearest-DSR severity attribute. | Numeric source value; `-1` if unavailable |
| `fire_was_prescribed` | Source prescribed-fire indicator. | Integer flag; `-1` if unavailable |
| `percent_contained` | Reported proportion of fire containment. | Percent (%); `-1` if unavailable |
| `fire_size` | Reported fire area in this version, including retained burned area after extinction. | Hectares (ha); `-1` if unavailable |
| `response_type` | Recorded fire management response category. | Source code; for example, `FUL`, `MOD`, or `MON` |
| `stage_of_control_status` | Reported fire control status in this version. | Code; `OC`: out of control, `BH`: being held, `UC`: under control, `EX`: extinguished |
| `situation_report_date` | Recorded situation report timestamp; may be revised or replaced by a January 1 placeholder in later versions. | ISO 8601 timestamp; no timezone suffix |
| `status_date` | Recorded fire status-update timestamp, distinct from report and version-validity timestamps. | ISO 8601 timestamp; no timezone suffix |
| `latitude` | Latitude of the reported fire location in this version. | Decimal degrees north |
| `longitude` | Longitude of the reported fire location in this version. | Decimal degrees east; negative values indicate west |
| `geometry` | Native source point geometry. | WKT point; EPSG:3978, metres |
| `fire_year` | Recorded year assigned to the fire, retained as supplied. | Integer source year; may differ from the report year |
| `status_year` | Year associated with the status timestamp. | Integer year |
| `record_start` | Beginning of this source record version's validity interval. | ISO 8601 timestamp; no timezone suffix |
| `record_end` | End of this source record version's validity interval; not a fire extinction date. | ISO 8601 timestamp; no timezone suffix; may extend beyond the latest observed update |
