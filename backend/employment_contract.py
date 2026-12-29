"""Arbeidsovereenkomst MIXMATE: tekst uit ingevulde velden, en de PDF daarvan (ook de getekende versie)."""
import base64
import io
from datetime import date

from fpdf import FPDF

REQUIRED = ("employer", "kvk", "name", "birth_date", "address", "function", "manager", "start_date",
            "hours_per_week", "salary_month", "holiday_days", "pension")
# Persoonsgegevens die de werkgever leeg mag laten; de medewerker vult ze dan zelf in vóór het tekenen.
PERSONAL = ("name", "birth_date", "address")
BLANK = "[door de werknemer in te vullen]"


def missing(f: dict) -> list:
    return [k for k in PERSONAL if not str(f.get(k) or "").strip()]


def check_personal(k: str, value: str) -> str:
    value = " ".join(str(value or "").split())[:200]
    if k == "name" and len(value.split()) < 2:
        raise ContractError("Vul je voornaam en achternaam in")
    if k == "birth_date" and not date(1920, 1, 1) <= _day(value) < date.today():
        raise ContractError("Controleer je geboortedatum")
    if k == "address" and len(value) < 8:
        raise ContractError("Vul je volledige adres en woonplaats in")
    return value


class ContractError(ValueError):
    pass


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ContractError("Vul een geldige datum in")


def _nl(d: date) -> str:
    months = "januari februari maart april mei juni juli augustus september oktober november december".split()
    return f"{d.day} {months[d.month - 1]} {d.year}"


def _months_later(d: date, months: int) -> date:
    y, m = d.year + (d.month - 1 + months) // 12, (d.month - 1 + months) % 12 + 1
    for day in range(d.day, 27, -1):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    return date(y, m, d.day)


def build_sections(f: dict) -> list:
    """[{title, paragraphs}] — controleert ook de wettelijke grenzen die hier makkelijk misgaan."""
    v = {k: str(f.get(k) or "").strip() for k in REQUIRED + ("end_date", "trial_months", "commission", "cao")}
    if any(not v[k] for k in REQUIRED if k not in PERSONAL):
        raise ContractError("Vul alle verplichte velden in")
    try:
        hours = float(v["hours_per_week"].replace(",", "."))
        salary = float(v["salary_month"].replace(".", "").replace(",", "."))
        holidays = float(v["holiday_days"].replace(",", "."))
        trial = int(v["trial_months"] or 0)
    except ValueError:
        raise ContractError("Uren, salaris, vakantiedagen en proeftijd moeten getallen zijn")
    if not 0 < hours <= 48 or salary <= 0:
        raise ContractError("Controleer de uren en het salaris")
    if holidays < hours / 2:       # wettelijk minimum: 4 x de wekelijkse arbeidsduur, in dagen van 8 uur
        raise ContractError(f"Bij {hours:g} uur per week is het wettelijk minimum {hours / 2:g} vakantiedagen")
    start = _day(v["start_date"])
    end = _day(v["end_date"]) if v["end_date"] else None
    if end and end <= start:
        raise ContractError("De einddatum ligt niet na de ingangsdatum")
    if end is None:
        max_trial = 2
    elif end < _months_later(start, 6):
        max_trial = 0
    elif end < _months_later(start, 24):
        max_trial = 1
    else:
        max_trial = 2
    if not 0 <= trial <= max_trial:
        raise ContractError(f"Bij deze looptijd is de proeftijd wettelijk maximaal {max_trial} maand(en)")

    euro = f"€ {salary:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    duration = [f"De werknemer treedt op {_nl(start)} in dienst."]
    if end:
        duration.append(f"De overeenkomst is aangegaan voor bepaalde tijd en eindigt van rechtswege op {_nl(end)}, zonder dat opzegging nodig is.")
        if end >= _months_later(start, 6):
            duration.append("De werkgever laat uiterlijk een maand voor de einddatum schriftelijk weten of de overeenkomst wordt voortgezet en zo ja, onder welke voorwaarden.")
        duration.append("Beide partijen kunnen de overeenkomst ook tussentijds opzeggen, met inachtneming van de wettelijke opzegtermijn.")
    else:
        duration.append("De overeenkomst is aangegaan voor onbepaalde tijd. Opzegging gebeurt met inachtneming van de wettelijke opzegtermijn.")
    duration.append(f"Er geldt een proeftijd van {trial} maand(en). Tijdens de proeftijd kan ieder van beide partijen de overeenkomst met onmiddellijke ingang beëindigen."
                    if trial else "Er geldt geen proeftijd.")

    pay = [f"Het brutosalaris bedraagt {euro} per maand bij {hours:g} uur per week, uit te betalen uiterlijk op de laatste dag van de maand. Het salaris is nooit lager dan het wettelijk minimumloon.",
           "De werknemer ontvangt 8% vakantiebijslag over het brutoloon, uit te betalen in mei, tenzij schriftelijk anders is afgesproken."]
    if v["commission"]:
        pay.append(v["commission"])
    pay.append(v["pension"])

    s = [
        ("1. Functie", [f"De werknemer treedt in dienst in de functie van {v['function']}. De directe leidinggevende is {v['manager']}.",
                        "De werknemer verricht ook andere werkzaamheden die redelijkerwijs bij de functie passen."]),
        ("2. Ingangsdatum, duur en proeftijd", duration),
        ("3. Werktijden en werkplek", [f"De arbeidsduur is gemiddeld {hours:g} uur per week.",
                                       "De werktijden zijn flexibel en liggen van maandag tot en met zaterdag tussen 8:00 en 20:00. Werknemer en leidinggevende stemmen de invulling samen af, binnen de Arbeidstijdenwet.",
                                       "Het werk kan remote of op kantoor worden verricht (Nijenkerckestraat 14, 7482 ZZ Haaksbergen), en bij klanten waar de functie dat vraagt."]),
        ("4. Salaris en vergoedingen", pay),
        ("5. Vakantie", [f"De werknemer heeft per kalenderjaar recht op {holidays:g} vakantiedagen bij de overeengekomen arbeidsduur, naar rato bij een dienstverband van minder dan een jaar.",
                         "Vakantie wordt in overleg met de leidinggevende opgenomen."]),
        ("6. Ziekte", ["De werknemer meldt zich vóór aanvang van de werkzaamheden ziek bij de leidinggevende.",
                       "Bij ziekte betaalt de werkgever het loon door volgens de wet (artikel 7:629 van het Burgerlijk Wetboek)."]),
        ("7. Werkkleding en bedrijfsmiddelen", ["MIXMATE verzorgt de werkkleding. De werknemer ontvangt deze op de eerste dag op kantoor.",
                                                "Bedrijfsmiddelen blijven eigendom van de werkgever en worden bij het einde van het dienstverband ingeleverd."]),
        ("8. Beoordeling", ["De werknemer in een verkoopfunctie wordt beoordeeld op de opgebrachte omzet (naar rato van gewerkte uren), de winstgevendheid van de verkopen, de bijverkoop en de verkoop van MIXCARE."]),
        ("9. Geheimhouding en beveiliging", ["De werknemer houdt tijdens en na het dienstverband alles geheim waarvan hij of zij weet of moet begrijpen dat het vertrouwelijk is, waaronder klantgegevens, prijsafspraken, cijfers, recepten en software.",
                                             "Inloggen op systemen van MIXMATE gebeurt met een authenticator-app. Wachtwoorden en codes worden niet gedeeld.",
                                             "Persoonsgegevens worden alleen verwerkt voor zover het werk dat vraagt, volgens de Algemene verordening gegevensbescherming."]),
        ("10. Intellectueel eigendom", ["Rechten op wat de werknemer in het kader van het werk maakt of ontwikkelt, komen toe aan de werkgever. Voor zover daarvoor een overdracht nodig is, draagt de werknemer die rechten hierbij over."]),
        ("11. Overige bepalingen", [v["cao"] or "Op deze overeenkomst is geen collectieve arbeidsovereenkomst van toepassing.",
                                    "Wijzigingen gelden alleen als ze schriftelijk zijn overeengekomen.",
                                    "Op deze overeenkomst is Nederlands recht van toepassing."]),
    ]
    intro = ("Partijen", [f"Werkgever: {v['employer']}, Nijenkerckestraat 14, 7482 ZZ Haaksbergen, KvK {v['kvk']}.",
                          f"Werknemer: {v['name'] or BLANK}, geboren op {_nl(_day(v['birth_date'])) if v['birth_date'] else BLANK}, wonende te {v['address'] or BLANK}.",
                          "Zij sluiten de volgende arbeidsovereenkomst."])
    return [{"title": t, "paragraphs": p} for t, p in [intro, *s]]


def render_pdf(title: str, sections: list, offered: str, proof: dict | None = None) -> bytes:
    pdf = FPDF(format="A4")
    pdf.core_fonts_encoding = "windows-1252"
    pdf.set_margins(22, 20, 22)
    pdf.set_auto_page_break(True, 20)
    pdf.add_page()

    def text(value, size=10.5, style="", gap=2.0, height=5.4):
        pdf.set_font("Helvetica", style, size)
        safe = str(value).encode("cp1252", "replace").decode("cp1252")
        pdf.multi_cell(0, height, safe, align="L", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(gap)

    text("MIXMATE", 11, "B", 1)
    text(title, 18, "B", 6, 8)
    for s in sections:
        text(s["title"], 12, "B", 1.5, 6)
        for p in s["paragraphs"]:
            text(p)
        pdf.ln(2)
    text("Ondertekening", 12, "B", 2, 6)
    text(offered)
    if not proof:
        text("De werknemer ondertekent deze overeenkomst digitaal in het personeelsdossier van MIXMATE.")
    else:
        text(f"Digitaal ondertekend door {proof['name']} ({proof['email']}) op {proof['when']}.")
        png = base64.b64decode(proof["signature"].split(",", 1)[1])
        if pdf.get_y() > 240:
            pdf.add_page()
        pdf.image(io.BytesIO(png), w=70)
        pdf.ln(3)
        for line in proof["lines"]:
            text(line, 8.5, "", 0.5, 4.4)
    return bytes(pdf.output())
