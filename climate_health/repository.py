"""Parameterized read-only repositories over the existing MySQL schema."""

import math

import pymysql


EXPECTED_COLUMNS = {
    "climate_data": {"id", "year", "month", "avg_temp", "solar_irradiance", "humidity"},
    "ua_places": {"geoname_id", "name", "latitude", "longitude", "population"},
    "hri_cache": {"lat", "lon", "fetched_at", "avg_temp", "solar", "humidity", "hri"},
    "hri_impacts": {"level", "impact", "recommendations", "diseases"},
}


# Official Ukrainian romanization (KMU 2010), which GeoNames names in ua_places follow.
LATIN = dict(zip("абвгґдезиіклмнопрстуф", "abvhgdezyiklmnoprstuf"), ж="zh", х="kh", ц="ts")
LATIN.update(ч="ch", ш="sh", щ="shch", є="ie", ї="i", й="i", ю="iu", я="ia")
LATIN.update({"ь": "", "ʼ": "", "'": "", "’": ""})
WORD_START = {"є": "ye", "ї": "yi", "й": "y", "ю": "yu", "я": "ya"}


def to_latin(text, y_forms=False):
    """Romanize Ukrainian Cyrillic so "Львів" finds "Lviv"; other characters stay as they are.

    y_forms spells є ї й ю я as ye yi y yu ya everywhere, the older style of many GeoNames
    names (Zaporizhzhya, Vinnytsya, Kropyvnytskyy).
    """
    result = []
    for index, char in enumerate(text):
        lower = char.lower()
        word_start = index == 0 or not (text[index - 1].isalpha() or text[index - 1] in "ʼ'’")
        if lower in WORD_START and (word_start or y_forms):
            result.append(WORD_START[lower])
        elif lower == "г" and index > 0 and text[index - 1].lower() == "з":
            result.append("gh")  # зг -> zgh, so it is not read as zh
        else:
            result.append(LATIN.get(lower, char))
    return "".join(result)


def schema_report(connection):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT TABLE_NAME,COLUMN_NAME FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE()"
        )
        actual = {}
        for table, column in cursor.fetchall():
            actual.setdefault(table, set()).add(column)
    missing = {
        table: sorted(columns - actual.get(table, set()))
        for table, columns in EXPECTED_COLUMNS.items()
        if columns - actual.get(table, set())
    }
    return {"compatible": not missing, "missing_columns": missing}


class ClimateRepository:
    def __init__(self, connection):
        self.connection = connection

    def observations(self, after_id, limit, year=None, month=None):
        clauses, params = ["id > %s"], [after_id]
        if year is not None:
            clauses.append("year=%s")
            params.append(year)
        if month is not None:
            clauses.append("month=%s")
            params.append(month)
        sql = (
            "SELECT id,year,month,avg_temp,solar_irradiance,humidity FROM climate_data WHERE "
            + " AND ".join(clauses)
            + " ORDER BY id LIMIT %s"
        )
        with self.connection.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(sql, (*params, limit + 1))
            rows = cursor.fetchall()
        has_more = len(rows) > limit
        result = []
        for source in rows[:limit]:
            row, issues = dict(source), []
            for name, low, high in (
                ("avg_temp", -100, 70),
                ("solar_irradiance", 0, 1600),
                ("humidity", 0, 100),
                ("year", 1800, 2200),
                ("month", 1, 12),
            ):
                value = row.get(name)
                if value is None:
                    issues.append(name + ":missing")
                elif not math.isfinite(float(value)) or not low <= float(value) <= high:
                    row[name] = None
                    issues.append(name + ":invalid")
            row["quality_issues"] = issues
            result.append(row)
        return result, (result[-1]["id"] if has_more and result else None)

    def places(self, south, north, west, east, limit):
        with self.connection.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(
                "SELECT geoname_id AS id,name,latitude AS lat,longitude AS lon,population "
                "FROM ua_places WHERE latitude BETWEEN %s AND %s "
                "AND longitude BETWEEN %s AND %s ORDER BY population DESC,geoname_id LIMIT %s",
                (south, north, west, east, limit),
            )
            rows = list(cursor.fetchall())
        for row in rows:
            if not all(
                row.get(key) is not None
                and math.isfinite(float(row[key]))
                and low <= float(row[key]) <= high
                for key, low, high in (("lat", -90, 90), ("lon", -180, 180))
            ):
                raise RuntimeError("Invalid geographic source data")
        return rows

    def search_places(self, query, limit):
        patterns = []
        for spelling in (to_latin(query), to_latin(query, y_forms=True)):
            escaped = spelling.replace("=", "==").replace("%", "=%").replace("_", "=_")
            patterns += ["%" + escaped + "%"] * 2
        match = "name LIKE %s ESCAPE '=' OR asciiname LIKE %s ESCAPE '='"
        with self.connection.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(
                "SELECT geoname_id AS id,name,latitude AS lat,longitude AS lon,population "
                f"FROM ua_places WHERE ({match} OR {match}) "
                "AND latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180 "
                "ORDER BY population DESC,geoname_id LIMIT %s",
                (*patterns, limit),
            )
            return list(cursor.fetchall())
