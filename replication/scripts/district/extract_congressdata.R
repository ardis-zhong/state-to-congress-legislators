# Pull the House district columns Table 8 uses out of CongressData (Grossmann, Lucas and Yoel 2025).
#
# INPUT:  congressdata_cache/congress.fst  (447 MB; download from https://ippsr.msu.edu/congressdata)
# OUTPUT: congressdata_cache/congressdata_district.csv  (one row per member-year, 1973 on; local only)
#
# USAGE (from the repo root; needs the R package fst):
#     Rscript replication/scripts/district/extract_congressdata.R
library(fst)
cols <- c("year", "st", "district_number", "bioguide",
          # Hunt (2022), from Adler's Congressional District Data File and the Census
          "cd_total_pop", "cd_land_area", "cd_pct_urban", "cd_pct_educ_undergrad", "cd_pct_race_black",
          # Foster-Molina, from the decennial Census and the American Community Survey (ACS)
          "medianIncome_foster", "prcntBA_foster", "prcntWhiteAll_foster", "prcntBlack_foster", "prcntHisp_foster",
          # ACS 1-year estimates, 2005-2019
          "totalpop", "median_houseincome", "percent_white_pop", "percent_black_pop", "percent_hispanic")
d <- read_fst("congressdata_cache/congress.fst", columns = cols)
d <- d[d$year >= 1973, ]
write.csv(d[order(d$year, d$st, d$district_number, d$bioguide), ],
          "congressdata_cache/congressdata_district.csv", row.names = FALSE, na = "")
cat(nrow(d), "member-years written\n")
