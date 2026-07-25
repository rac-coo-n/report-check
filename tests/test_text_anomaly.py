from report_qc.text_anomaly import find_text_anomalies


def fragments(text, **kwargs):
    return [item.fragment for item in find_text_anomalies(text, **kwargs)]


def test_configured_nonmedical_word_is_detected_with_or_without_a_unit():
    options = {"suspicious_words": ["出门"]}
    assert fragments("左乳内可见低回声：0.5x0.6出门", **options) == ["出门"]
    assert fragments("左乳内可见低回声：0.5x0.6cm出门", **options) == ["出门"]


def test_normal_measurement_suffixes_are_not_guessed_as_anomalies():
    text = "左乳结节0.5×0.6cm，边界清，距皮约0.3cm，大小约0.5cm"
    assert fragments(text, suspicious_words=["出门"]) == []


def test_keyboard_walk_is_detected_but_medical_abbreviation_is_allowed():
    assert fragments("甲状腺asdfgh回声", allowed_abbreviations=["CDFI"]) == ["asdfgh"]
    assert fragments("CDFI示血流信号", allowed_abbreviations=["CDFI"]) == []


def test_suspicious_words_are_deployment_configurable():
    text = "左乳内见低回声后患者离开"
    assert fragments(text, suspicious_words=[]) == []
    assert fragments(text, suspicious_words=["离开"]) == ["离开"]
