"""Ülke adları: yayın kurulunda yabancı üye tespiti (Sorumlu: Öğrenci 3).

DergiPark kurul kartında ülke ayrı satırdadır ve dili karışıktır ("Germany", "Güney Kore"); dergi sitelerinde ise
ülke kurum satırının içinde geçer ("University of Tabriz, Iran").
"""
import re

from app.services.journal_evidence.adaptive import fold

COUNTRIES = (
    "United States", "USA", "U.S.A.", "United Kingdom", "UK", "U.K.", "England", "Scotland", "Wales", "Germany",
    "France", "Italy", "Spain", "Portugal", "Netherlands", "Belgium", "Switzerland", "Austria", "Sweden", "Norway",
    "Denmark", "Finland", "Ireland", "Poland", "Czech Republic", "Czechia", "Hungary", "Romania", "Bulgaria", "Greece",
    "Serbia", "Croatia", "Slovenia", "Slovakia", "Bosnia", "North Macedonia", "Macedonia", "Albania", "Kosovo",
    "Ukraine", "Russia", "Georgia", "Azerbaijan", "Kazakhstan", "Uzbekistan", "Kyrgyzstan", "Turkmenistan", "Iran",
    "Iraq", "Syria", "Jordan", "Lebanon", "Israel", "Saudi Arabia", "Qatar", "United Arab Emirates", "UAE", "Bahrain",
    "Kuwait", "Oman", "Egypt", "Libya", "Tunisia", "Algeria", "Morocco", "Nigeria", "Ghana", "Kenya", "Ethiopia",
    "South Africa", "Pakistan", "India", "Bangladesh", "Sri Lanka", "China", "Japan", "Korea", "Taiwan", "Hong Kong",
    "Singapore", "Malaysia", "Indonesia", "Thailand", "Vietnam", "Philippines", "Australia", "New Zealand", "Canada",
    "Mexico", "Brazil", "Argentina", "Chile", "Colombia", "Peru", "Cyprus", "Mauritius", "Lithuania", "Latvia",
    "Estonia", "Belarus", "Moldova", "Montenegro", "Tajikistan", "Afghanistan", "Nepal", "Palestine", "Yemen",
    "Sudan", "Cameroon", "Senegal", "Tanzania", "Uganda", "Zimbabwe", "Ecuador", "Venezuela", "Cuba", "Uruguay",
    "Costa Rica", "Mongolia", "Luxembourg", "Iceland", "Malta",
)
TURKISH_NAMES = (
    "Amerika Birleşik Devletleri", "ABD", "Birleşik Krallık", "İngiltere", "İskoçya", "Almanya", "Fransa", "İtalya",
    "İspanya", "Portekiz", "Hollanda", "Belçika", "İsviçre", "Avusturya", "İsveç", "Norveç", "Danimarka", "Finlandiya",
    "İrlanda", "Polonya", "Çek Cumhuriyeti", "Çekya", "Macaristan", "Romanya", "Bulgaristan", "Yunanistan",
    "Sırbistan", "Hırvatistan", "Slovenya", "Slovakya", "Bosna Hersek", "Bosna-Hersek", "Bosna ve Hersek",
    "Kuzey Makedonya", "Makedonya", "Arnavutluk", "Kosova", "Ukrayna", "Rusya", "Rusya Federasyonu", "Gürcistan",
    "Azerbaycan", "Kazakistan", "Özbekistan", "Kırgızistan", "Türkmenistan", "İran", "Irak", "Suriye", "Ürdün",
    "Lübnan", "İsrail", "Suudi Arabistan", "Katar", "Birleşik Arap Emirlikleri", "Bahreyn", "Kuveyt", "Umman", "Mısır",
    "Libya", "Tunus", "Cezayir", "Fas", "Nijerya", "Gana", "Etiyopya", "Güney Afrika", "Hindistan", "Bangladeş",
    "Çin", "Japonya", "Güney Kore", "Kore", "Tayvan", "Hong Kong", "Singapur", "Malezya", "Endonezya", "Tayland",
    "Filipinler", "Avustralya", "Yeni Zelanda", "Kanada", "Meksika", "Brezilya", "Arjantin", "Şili", "Kolombiya",
    "Güney Kıbrıs Rum Kesimi", "Litvanya", "Letonya", "Estonya", "Belarus", "Moldova", "Karadağ", "Tacikistan",
    "Afganistan", "Filistin", "Moğolistan", "Lüksemburg", "İzlanda", "Malta",
)
OFFICIAL_NAMES = (
    "United States of America", "Russian Federation", "South Korea", "Republic of Korea", "Korea, Republic of",
    "Bosnia and Herzegovina", "Viet Nam", "Iran, Islamic Republic of", "Islamic Republic of Iran", "The Netherlands",
    "Syrian Arab Republic", "Republic of Moldova",
)
HOME = {fold(n) for n in ("Türkiye", "Turkey", "Turkiye", "Türkiye Cumhuriyeti", "Republic of Turkey")}
# KKTC kurumları YÖK denetimindedir; yabancı kurul kanıtı olarak tartışmalı olduğundan yabancı SAYILMAZ
NORTH_CYPRUS = {fold(n) for n in ("Kuzey Kıbrıs Türk Cumhuriyeti", "KKTC", "TRNC", "North Cyprus", "Northern Cyprus",
                                  "Turkish Republic of Northern Cyprus")}
_FOREIGN = {fold(n) for n in (*COUNTRIES, *TURKISH_NAMES, *OFFICIAL_NAMES)}


def country_line(line: str) -> bool | None:
    """Satır yalnızca bir ülke adıysa: yabancı -> True, Türkiye/KKTC -> False. Ülke adı değilse None."""
    f = fold(line)
    if f in HOME or f in NORTH_CYPRUS:
        return False
    return True if f in _FOREIGN else None


def foreign_countries(text: str) -> list[str]:
    """Metinde (kelime sınırıyla) geçen Türkiye dışı ülke adları, geçiş sırasıyla."""
    text = re.sub(r"(?i)(turkish republic of )?north(ern)? cyprus", " ", text)
    text = re.sub(r"(?i)\bnew[ -]mexico\b", " ", text)  # ABD eyaleti
    # \b yerine harf/rakam sınırı: "U.S.A." gibi noktayla biten adlar da eşleşsin, "DEMİRKIRAN" eşleşmesin
    hits = [(m.start(), c) for c in COUNTRIES if (m := re.search(rf"(?<!\w){re.escape(c)}(?!\w)", text))]
    return [c for _, c in sorted(hits)]
