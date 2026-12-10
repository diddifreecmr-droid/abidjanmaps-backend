import pytest

from scripts.import_osm_addresses import address_row, clean, parse_bbox


def test_a_point_with_number_and_street_becomes_a_row():
    row = address_row(
        {
            "addr:housenumber": " 461 ",
            "addr:street": "Avenue Haycinthe Leroux",
            "addr:city": "Marcory",
            "source": "MCLU/PADA",
            "source:date": "2021-11-03",
        },
        -3.97271,
        5.29725,
        123,
    )

    assert row["house_number"] == "461" and row["street"] == "Avenue Haycinthe Leroux"
    assert row["city"] == "Marcory" and row["suburb"] is None
    assert row["source"] == "MCLU/PADA" and row["source_date"] == "2021-11-03"
    assert row["location"] == "SRID=4326;POINT(-3.97271 5.29725)"
    assert (row["osm_type"], row["osm_id"]) == ("node", 123)


@pytest.mark.parametrize(
    "tags",
    [
        {"addr:street": "Rue A"},
        {"addr:housenumber": "5"},
        {"addr:housenumber": "  ", "addr:street": "Rue A"},
        {},
    ],
)
def test_a_point_without_number_or_street_is_not_an_address(tags):
    assert address_row(tags, -4.0, 5.3, 1) is None


def test_long_values_are_cut_to_the_column_size():
    assert len(clean("x" * 500, 255)) == 255
    assert clean(None, 10) is None


def test_bbox_is_checked():
    assert parse_bbox("-4.4,5.1,-3.7,5.7") == (-4.4, 5.1, -3.7, 5.7)
    for bad in ("a,b,c,d", "-3.7,5.1,-4.4,5.7", "1,2,3"):
        with pytest.raises(SystemExit):
            parse_bbox(bad)
