from dealbot.models.ad import Ad
from dealbot.services.ad_analyzer import AdAnalyzer


def test_ad_analyzer_detects_multiple_scooters_engine_blocks_cc_and_parts() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP 70cc en Runner FXR 180cc project",
        url="https://example.com/zip-runner",
        description=(
            "Piaggio en Minarelli horizontaal blok. "
            "Malossi Sport, Yasuni C16, PWK24, Malossi Multivar, MVT, VL14."
        ),
    )

    analysis = analyzer.analyze(ad)

    assert "Piaggio Zip SP" in analysis.scooters
    assert "Runner FXR" in analysis.scooters
    assert "Piaggio" in analysis.engine_blocks
    assert "Minarelli horizontaal" in analysis.engine_blocks
    assert "70cc" in analysis.displacements
    assert "180cc" in analysis.displacements
    assert "Cilinders" in analysis.found_parts
    assert "Malossi Sport" in analysis.found_parts["Cilinders"]
    assert "Uitlaten" in analysis.found_parts
    assert "Yasuni C16" in analysis.found_parts["Uitlaten"]


def test_ad_analyzer_groups_parts_per_brand() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/brand-grouping",
        description=(
            "Malossi Sport, Malossi Multivar en Malossi Delta Clutch. "
            "Stage6 Torque Control en Yasuni R."
        ),
    )

    analysis = analyzer.analyze(ad)

    assert "Malossi" in analysis.parts_by_brand
    assert "Sport cilinder" in analysis.parts_by_brand["Malossi"]
    assert "Multivar" in analysis.parts_by_brand["Malossi"]
    assert "Delta Clutch" in analysis.parts_by_brand["Malossi"]
    assert "Stage6" in analysis.parts_by_brand
    assert "Torque Control" in analysis.parts_by_brand["Stage6"]
    assert "Yasuni" in analysis.parts_by_brand
    assert "R" in analysis.parts_by_brand["Yasuni"]


def test_ad_analyzer_avoids_duplicate_matches_and_prefers_specific_terms() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP met Malossi Sport en ook Malossi",
        url="https://example.com/specificity",
        description="Malossi Sport 70cc cilinder",
    )

    analysis = analyzer.analyze(ad)

    assert "Malossi Sport" in analysis.found_parts["Cilinders"]
    assert "Malossi" not in analysis.found_parts["Cilinders"]


def test_ad_analyzer_revisions_and_damage_subcategories() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/revision-damage",
        description=(
            "Volledig gereviseerd met nieuwe lagers en nieuwe krukas. "
            "Loopt niet, kappenschade en geen kenteken."
        ),
    )

    analysis = analyzer.analyze(ad)

    assert analysis.revision_status == "Complete revisie"
    assert "volledig gereviseerd" in analysis.revisions
    assert "nieuwe lagers" in analysis.revisions
    assert "nieuwe krukas" in analysis.revisions
    assert "Motorisch" in analysis.damage_by_category
    assert "loopt niet" in analysis.damage_by_category["Motorisch"]
    assert "Optisch" in analysis.damage_by_category
    assert "kappenschade" in analysis.damage_by_category["Optisch"]
    assert "Papieren" in analysis.damage_by_category
    assert "geen kenteken" in analysis.damage_by_category["Papieren"]


def test_ad_analyzer_detects_missing_parts_and_confidence_levels() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP zonder uitlaat",
        url="https://example.com/missing-confidence",
        description=(
            "Geen carburateur en mist kappen. "
            "Malossi 172 en Malossi."
        ),
    )

    analysis = analyzer.analyze(ad)

    assert "zonder uitlaat" in analysis.missing_parts
    assert "geen carburateur" in analysis.missing_parts
    assert "mist kappen" in analysis.missing_parts
    assert analysis.match_confidence["Malossi 172"] == 1.0
    assert analysis.match_confidence["Malossi"] == 0.4


def test_ad_analyzer_uses_properties_and_extra_text_inputs() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/extra",
        description="Basis advertentie",
    )

    analysis = analyzer.analyze(
        ad,
        properties={"eigenschappen": "PWK21, Yasuni Z"},
        extra_text=["nieuwe keerringen", "Stage6 Sport Pro"],
    )

    assert "PWK21" in analysis.found_parts["Carburateurs"]
    assert "Yasuni Z" in analysis.found_parts["Uitlaten"]
    assert "Stage6 Sport Pro" in analysis.found_parts["Variateurs"]
    assert "nieuwe keerringen" in analysis.revisions


def test_ad_analyzer_detects_setup_and_analysis_summary() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP 70cc",
        url="https://example.com/setup-summary",
        description="Malossi Sport, Yasuni R, PWK21, Malossi Multivar en Piaggio blok.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.likely_setup == "70cc Sport"
    assert analysis.setup_class == "Sportsetup"
    assert "Complete sportsetup" in analysis.recognized_builds
    assert analysis.setup_summary == "Deze scooter lijkt een sportief opgebouwde straatsetup te hebben."
    assert analysis.technical_assessment == ["Onderdelen lijken goed op elkaar afgestemd."]
    assert analysis.technical_conclusion == [
        "Waarschijnlijk een nette sportsetup.",
        "Geschikt voor straatgebruik.",
        "Bevat meerdere kwaliteitsonderdelen.",
    ]
    assert any(item.startswith("Scooter:") for item in analysis.analysis_summary)
    assert any(item.startswith("Cilinder:") for item in analysis.analysis_summary)


def test_ad_analyzer_detects_race_setup() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/race-setup",
        description="Malossi MHR Team, Yasuni C21, PWK28 en Overrange.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.likely_setup == "Race setup"
    assert analysis.setup_class == "Race"
    assert "Race setup" in analysis.recognized_builds


def test_ad_analyzer_detects_midrace_setup() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/midrace-setup",
        description="Stage6 Racing, PWK26, Yasuni C16 en Stage6 Sport Pro op Piaggio blok.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.setup_class == "Mid-race"
    assert analysis.likely_setup == "Mid-race"


def test_ad_analyzer_detects_circuit_setup() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP circuit",
        url="https://example.com/circuit-setup",
        description="Malossi MHR Team, PWK34, Stage6 R/T en Overrange op Piaggio blok.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.setup_class == "Circuit"
    assert analysis.likely_setup == "Circuit"


def test_ad_analyzer_marks_large_carb_as_unusual_for_sport_setup() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/large-carb",
        description="Piaggio blok met Malossi Sport, PWK30 en Yasuni R.",
    )

    analysis = analyzer.analyze(ad)

    assert "Carburateur lijkt erg groot voor deze setup." in analysis.technical_assessment


def test_ad_analyzer_detects_missing_cylinder_information() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/missing-cylinder",
        description="Yasuni R, PWK21 en VL13 aanwezig op Piaggio blok.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.missing_information == ["Cilinder wordt nergens genoemd."]


def test_ad_analyzer_detects_originality_inconsistency() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Originele Piaggio Zip SP",
        url="https://example.com/originality",
        description="Origineel gehouden scooter met Malossi Sport en Yasuni R.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.inconsistencies == [
        "Advertentie noemt originele scooter maar bevat tuningonderdelen."
    ]


def test_ad_analyzer_detects_unusual_50cc_large_carb_combination() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP 50cc",
        url="https://example.com/50cc-large-carb",
        description="50cc setup met PWK30 en Piaggio blok.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.inconsistencies == [
        "50cc met grote carburateur is een ongebruikelijke combinatie."
    ]


def test_ad_analyzer_detects_electrical_and_frame_damage() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP schadeproject",
        url="https://example.com/electrical-frame-damage",
        description="Geen vonk, kabelboom slecht en frame schade bij het balhoofd.",
    )

    analysis = analyzer.analyze(ad)

    assert "Elektrisch" in analysis.damage_by_category
    assert "geen vonk" in analysis.damage_by_category["Elektrisch"]
    assert "Frame" in analysis.damage_by_category
    assert "frame schade" in analysis.damage_by_category["Frame"]


def test_ad_analyzer_collects_maintenance_checks_from_knowledge_base() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/maintenance-checks",
        description="Malossi Sport, BGM krukas, PWK21 en Yasuni R.",
    )

    analysis = analyzer.analyze(ad)

    assert "Vraag wanneer de zuiger vervangen is." in analysis.maintenance_checks
    assert "Controleer compressie." in analysis.maintenance_checks
    assert "Controleer speling op de krukas." in analysis.maintenance_checks


def test_ad_analyzer_uses_consistent_conclusion_for_incomplete_setup() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/incomplete-conclusion",
        description="Originele scooter met PWK21 en Yasuni R.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.technical_conclusion == [
        "Technische setup oogt niet volledig consistent.",
        "Vraag door naar de exacte onderdelen en afstelling.",
        "Controleer of de advertentietekst overeenkomt met de daadwerkelijke opbouw.",
    ]


def test_ad_analyzer_detects_performance_maintenance_and_sales_reason() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/performance-maintenance-sales",
        description=(
            "Loopt 110 km/u op GPS, 18pk op rollerbank. "
            "Olie vervangen, nieuwe snaar, nieuwe remmen. "
            "Verkoop wegens rijbewijs en geen tijd."
        ),
    )

    analysis = analyzer.analyze(ad)

    assert "Topsnelheid 110 km/u" in analysis.performance
    assert "GPS-meting genoemd" in analysis.performance
    assert "Rollerbank aanwezig" in analysis.performance
    assert "Vermogen 18 pk" in analysis.performance
    assert "olie vervangen" in analysis.maintenance
    assert "nieuwe snaar" in analysis.maintenance
    assert "nieuwe remmen" in analysis.maintenance
    assert "rijbewijs" in analysis.sales_reasons
    assert "geen tijd" in analysis.sales_reasons


def test_ad_analyzer_detects_complete_block_revision_phrase() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP",
        url="https://example.com/complete-revision",
        description="Nieuw blok opgebouwd met nieuwe krukas en nieuwe lagers.",
    )

    analysis = analyzer.analyze(ad)

    assert analysis.complete_block_revision is True
    assert analysis.revisions[0] == "Complete blokrevisie"


def test_ad_analyzer_respects_word_boundaries() -> None:
    analyzer = AdAnalyzer()
    ad = Ad(
        title="Piaggio Zip SP runner-up sticker",
        url="https://example.com/word-boundary",
        description="Zipper tas aanwezig, geen Runner FXR model.",
    )

    analysis = analyzer.analyze(ad)

    assert "Piaggio Zip SP" in analysis.scooters
    assert "Runner" not in analysis.scooters
