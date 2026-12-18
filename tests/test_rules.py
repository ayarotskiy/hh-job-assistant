import pytest

import rules

CRIT = {"min_salary": 300000, "stop_words": ["C#", ".NET"], "plus_words": ["LLM"], "stack": ["Symfony"]}


def vac(**kw):
    v = {
        "title": "Lead",
        "text": "Работа с LLM",
        "format": "remote",
        "accredited": 1,
        "data": {"salary_from": 350000, "salary_to": 450000, "currency": "RUR", "gross": False},
    }
    v.update(kw)
    return v


def signs(reasons):
    return [r[0] for r in reasons]


def test_yes():
    verdict, reasons = rules.score(vac(), CRIT)
    assert verdict == "yes"
    assert signs(reasons) == ["+"]
    assert "LLM" in reasons[0][1]


def test_plus_words_and_stack_are_named():
    _, reasons = rules.score(vac(text="Symfony и llm"), CRIT)
    assert sorted(r[1] for r in reasons) == ["«LLM» в тексте", "«Symfony» (стек) в тексте"]


def test_no_remote():
    verdict, reasons = rules.score(vac(format="office,hybrid"), CRIT)
    assert verdict == "no"
    assert reasons[0][0] == "-"
    assert "удалёнки нет" in reasons[0][1]


def test_office_in_listed_city_is_question():
    crit = dict(CRIT, cities=["Новосибирск"])
    verdict, reasons = rules.score(vac(format="office,hybrid", city="Новосибирск"), crit)
    assert verdict == "maybe"
    assert "Новосибирск" in reasons[0][1]
    assert rules.score(vac(format="office", city="Москва"), crit)[0] == "no"


def test_no_ai_marked_when_only_stack():
    verdict, reasons = rules.score(vac(text="Symfony"), CRIT)
    assert verdict == "maybe"
    assert "ИИ в разработке не упомянут" in " ".join(r[1] for r in reasons)


def test_no_accreditation():
    verdict, reasons = rules.score(vac(accredited=0), CRIT)
    assert verdict == "no"
    assert "аккредитации" in reasons[0][1]


def test_salary_net_vs_gross():
    low = {"salary_from": None, "salary_to": 330000, "currency": "RUR"}
    assert rules.score(vac(data={**low, "gross": False}), CRIT)[0] == "yes"
    verdict, reasons = rules.score(vac(data={**low, "gross": True}), CRIT)  # 330000 * 0.87 = 287100
    assert verdict == "no"
    assert "287 100" in reasons[0][1]
    assert rules.score(vac(data={**low, "gross": False, "salary_to": 299999}), CRIT)[0] == "no"


def test_open_ended_salary_not_rejected():
    d = {"salary_from": 100000, "salary_to": None, "currency": "RUR", "gross": True}
    assert rules.score(vac(data=d), CRIT)[0] == "yes"


def test_stop_word_quote():
    text = "x" * 60 + " нужен опыт C# от трёх лет " + "y" * 60
    verdict, reasons = rules.score(vac(text=text), CRIT)
    assert verdict == "no"
    msg = reasons[0][1]
    assert "стоп-слово «C#» в тексте" in msg
    assert "«…" + "x" * 28 + " нужен опыт C# от трёх лет " + "y" * 27 + "…»" in msg


def test_stop_word_in_title_and_boundaries():
    verdict, reasons = rules.score(vac(title="Backend (.NET)"), CRIT)
    assert verdict == "no"
    assert "в названии" in reasons[0][1]
    assert rules.score(vac(text="LLM, ASP.NETCORE"), CRIT)[0] == "yes"


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"accredited": None}, ("?", "аккредитация неизвестна")),
        ({"format": ""}, ("?", "формат работы неизвестен")),
        ({"data": {}}, ("?", "зарплата не указана")),
    ],
    ids=["accreditation", "format", "salary"],
)
def test_risks(kw, reason):
    _, r = rules.score(vac(**kw), CRIT)
    assert reason in r


def test_risk_salary_not_in_roubles():
    _, r = rules.score(vac(data={"salary_from": 5000, "salary_to": 6000, "currency": "USD"}), CRIT)
    assert [x for x in r if x[0] == "?"] == [("?", "зарплата не в рублях (USD)")]


def test_risk_card_only():
    _, r = rules.score(vac(text=""), CRIT)
    assert any("только по карточке" in x[1] for x in r)


@pytest.mark.parametrize(
    ("kw", "verdict"),
    [
        ({}, "yes"),
        ({"text": "без плюсов"}, "no"),
        ({"text": "только Symfony"}, "maybe"),
        ({"text": ""}, "maybe"),
        ({"accredited": None}, "maybe"),
        ({"format": ""}, "maybe"),
        ({"text": "C#"}, "no"),
    ],
    ids=["all-match", "no-plus", "stack-only", "card-only", "accreditation-unknown", "format-unknown", "stop-word"],
)
def test_three_outcomes(kw, verdict):
    assert rules.score(vac(**kw), CRIT)[0] == verdict


def test_stack_alone_is_not_yes():
    verdict, _ = rules.score(vac(title="C#-разработчик", text="C#, Symfony"), dict(CRIT, stop_words=[]))
    assert verdict == "maybe"


@pytest.mark.parametrize(("text", "verdict"), [("агентной разработки и AI-агенты", "yes"), ("субагентной", "no")])
def test_prefix_word(text, verdict):
    crit = dict(CRIT, plus_words=["агентн*", "AI-агент*"])
    assert rules.score(vac(text=text), crit)[0] == verdict


ROLES_CRIT = dict(CRIT, roles=["PHP", "архитект*"], title_stop=["QA", "Go"])


@pytest.mark.parametrize(
    ("kw", "verdict"),
    [
        ({"title": "Senior PHP-разработчик"}, "yes"),
        ({"title": "Ведущий архитектор"}, "yes"),
        ({"title": "QA Team Lead PHP"}, "no"),
        ({"title": "Старший Go-разработчик PHP"}, "no"),
        # стоп по названию не срабатывает на текст
        ({"title": "PHP", "text": "LLM, интеграция с QA и Go"}, "yes"),
    ],
    ids=["role-php", "role-prefix", "title-stop-qa", "title-stop-go", "title-stop-not-in-text"],
)
def test_roles_and_title_stop(kw, verdict):
    assert rules.score(vac(**kw), ROLES_CRIT)[0] == verdict


def test_title_without_listed_role_is_question():
    v, r = rules.score(vac(title="Senior frontend developer"), ROLES_CRIT)
    assert v == "maybe"
    assert "в названии нет должности из списка ролей" in [x[1] for x in r]


def test_no_defaults():
    verdict, _ = rules.score(vac(text="C# и .NET"), {})
    assert verdict == "maybe"
