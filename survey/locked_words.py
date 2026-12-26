"""Invented names and sentences for the locked set, in thirteen languages.

If you work on the detection engine, do not read this or any other `locked` module.
Nobody named here exists. A sentence has one {n}, always between two spaces or
beside a full stop or comma, so a cover over the name has close neighbours.
"""

from dataclasses import dataclass


@dataclass
class Lang:
    title: str
    names: list
    say: list
    fill: list
    cols: tuple
    """Headings: name, date, amount, address."""
    places: list
    """Two lines each, as on an envelope."""
    stamp: str
    codes: list
    """What is printed on or beside a finished redaction."""
    money: str = "{:,.2f}"
    day: str = "{d:02}.{m:02}.{y}"


LANGS = {
    "en": Lang(
        "Minutes of the tenants meeting",
        ["Harriet Colbeck", "Desmond Ayling", "Priya Nandakumar", "Tobias Fenwright",
         "Moira Gilhooly", "Calvin Oduya", "Lorna Tweddle", "Ewan Strickmoor",
         "Beatrix Holloran", "Jerome Pickard", "Ines Valcourt", "Rufus Demby"],
        ["The complaint was filed by {n}, who lives next door.",
         "On Tuesday {n} returned the parking permit.",
         "Payment to {n} is still open.",
         "We spoke with {n} about the water damage.",
         "Please send the contract to {n} by Friday."],
        ["The next inspection takes place in March.", "All prices include tax.",
         "Please keep this letter with your records.",
         "The office is closed on public holidays.",
         "Two copies were handed out at the meeting."],
        ("Name", "Date", "Amount", "Address"),
        [("14 Cobblers Row", "Wexbridge"), ("7 Lantern Hill", "Dunmarsh")],
        "CONFIDENTIAL",
        ["REDACTED", "(b)(6)", "Privileged", "[name removed]", "Ex. 4", "Withheld"],
        "{:,.2f}", "{d} March {y}",
    ),
    "de": Lang(
        "Protokoll der Hausversammlung",
        ["Friederike Böhmler", "Jörg Wüstenhagen", "Annegret Süßkind", "Malte Quandtke",
         "Heidrun Zöllig", "Ulf Brömstrup"],
        ["Die Kündigung wurde von {n} unterschrieben.",
         "Am Montag hat {n} den Schlüssel abgeholt.",
         "Die Überweisung an {n} steht noch aus."],
        ["Die nächste Prüfung findet im März statt.", "Alle Preise enthalten die Steuer.",
         "Bitte bewahren Sie dieses Schreiben auf.", "Das Büro ist montags geöffnet."],
        ("Name", "Datum", "Betrag", "Anschrift"),
        [("Gerberweg 14", "Oberlinden"), ("Mühlgasse 3", "Kaltenrode")],
        "VERTRAULICH", ["geschwärzt", "Betriebsgeheimnis", "§ 5 IFG"],
        "{:.2f} EUR",
    ),
    "fr": Lang(
        "Compte rendu de la réunion",
        ["Clémence Audrain", "Hervé Lacassin", "Maëlys Ferrandou", "Gaëtan Bréhaut",
         "Noémie Tarquin", "Éloi Vasseaux"],
        ["La plainte a été déposée par {n} en janvier.",
         "Lundi matin, {n} a rendu les clés.",
         "Le virement destiné à {n} reste en attente."],
        ["La prochaine visite aura lieu en mars.", "Tous les prix sont hors taxes.",
         "Merci de conserver ce courrier.", "Le bureau est fermé le lundi."],
        ("Nom", "Date", "Montant", "Adresse"),
        [("14 rue des Tanneurs", "Valcombe"), ("3 impasse du Four", "Brissac")],
        "CONFIDENTIEL", ["occulté", "Secret des affaires", "art. 6"],
        "{:.2f} EUR", "{d:02}/{m:02}/{y}",
    ),
    "es": Lang(
        "Acta de la reunión de vecinos",
        ["Íñigo Bermúdez", "Rocío Peñalver", "Aurelio Castañeda", "Begoña Urrutia",
         "Maximino Ibáñez", "Candela Muñiz"],
        ["La queja fue presentada por {n} en enero.",
         "El lunes {n} devolvió las llaves.",
         "El pago a {n} sigue pendiente."],
        ["La próxima inspección será en marzo.", "Los precios incluyen impuestos.",
         "Conserve esta carta con sus papeles.", "La oficina cierra los lunes."],
        ("Nombre", "Fecha", "Importe", "Dirección"),
        [("Calle Olivar 14", "Villamora"), ("Plaza Nueva 3", "Peñaclara")],
        "CONFIDENCIAL", ["tachado", "Dato personal", "art. 15"],
        "{:.2f} EUR", "{d:02}/{m:02}/{y}",
    ),
    "pt": Lang(
        "Ata da reunião de moradores",
        ["Conceição Falcão", "Inácio Brandão", "Lídia Quintães", "Tomé Assunção",
         "Graça Noronha", "Estêvão Magalhães"],
        ["A queixa foi apresentada por {n} em janeiro.",
         "Na segunda-feira {n} devolveu as chaves.",
         "O pagamento a {n} continua pendente."],
        ["A próxima inspeção será em março.", "Os preços incluem impostos.",
         "Guarde esta carta com os seus documentos.", "O balcão fecha às segundas."],
        ("Nome", "Data", "Valor", "Morada"),
        [("Rua das Flores 14", "Vila Serena"), ("Travessa do Poço 3", "Alvorim")],
        "CONFIDENCIAL", ["expurgado", "Dado pessoal", "art. 6"],
        "{:.2f} EUR", "{d:02}/{m:02}/{y}",
    ),
    "pl": Lang(
        "Protokół z zebrania mieszkańców",
        ["Bożena Świątek", "Grzegorz Żółkiewicz", "Małgorzata Dębińska", "Łukasz Wróblak",
         "Jadwiga Ćwiklińska", "Mieczysław Gąsior"],
        ["Skargę złożyła w styczniu {n} z parteru.",
         "W poniedziałek {n} zwróci klucze.",
         "Przelew dla {n} nadal czeka."],
        ["Następna kontrola odbędzie się w marcu.", "Wszystkie ceny zawierają podatek.",
         "Prosimy zachować to pismo.", "Biuro jest nieczynne w święta."],
        ("Nazwisko", "Data", "Kwota", "Adres"),
        [("ul. Garbarska 14", "Nowy Brzeg"), ("ul. Młyńska 3", "Zalesin")],
        "POUFNE", ["zaczerniono", "Dane osobowe", "art. 5"],
        "{:.2f} PLN",
    ),
    "el": Lang(
        "Πρακτικά της συνέλευσης",
        ["Ευανθία Καραμπέτσου", "Θρασύβουλος Μηλιώνης", "Χρυσούλα Ντάβαρη",
         "Ξενοφών Τζιράκης", "Πηνελόπη Γαλανού", "Λάμπρος Ψαρουδάκης"],
        ["Η καταγγελία έγινε από {n} τον Ιανουάριο.",
         "Τη Δευτέρα {n} επέστρεψε τα κλειδιά.",
         "Η πληρωμή προς {n} εκκρεμεί."],
        ["Ο επόμενος έλεγχος γίνεται τον Μάρτιο.", "Οι τιμές περιλαμβάνουν φόρο.",
         "Κρατήστε αυτή την επιστολή.", "Το γραφείο κλείνει τις αργίες."],
        ("Όνομα", "Ημερομηνία", "Ποσό", "Διεύθυνση"),
        [("Οδός Ελαιών 14", "Νέα Πέτρα"), ("Οδός Μύλου 3", "Καλλιρρόη")],
        "ΕΜΠΙΣΤΕΥΤΙΚΟ", ["διαγράφηκε", "Προσωπικά δεδομένα"],
        "{:.2f} EUR", "{d:02}/{m:02}/{y}",
    ),
    "ru": Lang(
        "Протокол собрания жильцов",
        ["Аглая Верещагина", "Тимофей Щукарёв", "Ульяна Подольцева", "Ярослав Журбин",
         "Клавдия Энтова", "Феликс Мышляев"],
        ["Жалобу подала в январе {n} с первого этажа.",
         "В понедельник {n} вернёт ключи.",
         "Перевод для {n} ещё не отправлен."],
        ["Следующая проверка пройдёт в марте.", "Все цены указаны с налогом.",
         "Просим сохранить это письмо.", "Контора закрыта по праздникам."],
        ("Имя", "Дата", "Сумма", "Адрес"),
        [("ул. Кожевников 14", "Новоозёрск"), ("Мельничный пер. 3", "Заречный")],
        "КОНФИДЕНЦИАЛЬНО", ["изъято", "Личные данные"],
        "{:.2f} руб.",
    ),
    "hi": Lang(
        "निवासी सभा का विवरण",
        ["कमलेश वर्धन", "सुनीता अग्रहरि", "भूपेंद्र चतुर्वेदी", "रश्मि कुलश्रेष्ठ",
         "नरोत्तम झा", "प्रज्ञा सिसोदिया"],
        ["यह शिकायत जनवरी में {n} ने दर्ज की थी",
         "सोमवार को {n} ने चाबी लौटा दी",
         "अभी तक {n} का भुगतान बाकी है"],
        ["अगली जाँच मार्च में होगी", "सभी कीमतों में कर शामिल है",
         "कृपया यह पत्र संभाल कर रखें", "कार्यालय रविवार को बंद रहता है"],
        ("नाम", "दिनांक", "राशि", "पता"),
        [("मोची गली 14", "नयापुर"), ("चक्की मार्ग 3", "रामगंज")],
        "गोपनीय", ["हटाया गया", "निजी जानकारी"],
        "{:.2f}", "{d:02}/{m:02}/{y}",
    ),
    "ar": Lang(
        "محضر اجتماع السكان",
        ["سهام الدروبي", "نادر البيطار", "لمياء الحسيني", "وائل القباني",
         "عبير الشامي", "فراس الزعبي"],
        ["قدم الشكوى في يناير {n} من الطابق الأول",
         "يوم الاثنين أعاد {n} مفاتيح المكتب",
         "ما زالت الدفعة إلى {n} معلقة"],
        ["سيتم الفحص القادم في شهر مارس", "جميع الأسعار تشمل الضريبة",
         "يرجى الاحتفاظ بهذه الرسالة", "المكتب مغلق أيام العطل"],
        ("الاسم", "التاريخ", "المبلغ", "العنوان"),
        [("شارع الدباغين 14", "البلدة الجديدة"), ("شارع الطاحونة 3", "وادي النور")],
        "سري", ["محجوب", "بيانات شخصية"],
        "{:.2f}", "{d:02}/{m:02}/{y}",
    ),
    "he": Lang(
        "פרוטוקול אסיפת הדיירים",
        ["עדינה ברקוביץ", "גדעון שפילמן", "רונית אלקיים", "נחום זילבר",
         "תמנע חרמוני", "איתמר דגני"],
        ["התלונה הוגשה בינואר על ידי {n} מהקומה הראשונה",
         "ביום שני החזיר {n} את המפתחות",
         "התשלום עבור {n} עדיין פתוח"],
        ["הבדיקה הבאה תתקיים במרץ", "כל המחירים כוללים מס",
         "נא לשמור את המכתב הזה", "המשרד סגור בחגים"],
        ("שם", "תאריך", "סכום", "כתובת"),
        [("רחוב הבורסקאים 14", "נווה שקט"), ("סמטת הטחנה 3", "גבעת אלון")],
        "סודי", ["הושחר", "מידע אישי"],
        "{:.2f}",
    ),
    "zh": Lang(
        "住户会议记录",
        ["欧阳文博", "慕容晓岚", "闻人景行", "钟离若溪", "上官予安", "诸葛明轩"],
        ["一月份的投诉由{n}提出。", "星期一{n}归还了钥匙。", "付给{n}的款项尚未结清。"],
        ["下次检查在三月进行。", "所有价格均含税。", "请妥善保管此信。", "节假日办公室关闭。"],
        ("姓名", "日期", "金额", "地址"),
        [("皮匠街14号", "新桥镇"), ("磨坊巷3号", "青石村")],
        "机密", ["已删除", "个人信息"],
        "{:.2f}", "{y}年{m}月{d}日",
    ),
    "ja": Lang(
        "入居者会議の議事録",
        ["綾小路かえで", "東雲健太郎", "五十嵐みのり", "早乙女蓮", "勅使河原茜", "百々瀬航"],
        ["一月の苦情は{n}から出されました。", "月曜日に{n}が鍵を返しました。",
         "先月の{n}への支払いはまだです。"],
        ["次の点検は三月に行います。", "価格はすべて税込みです。",
         "この手紙は保管してください。", "祝日は事務所を閉めます。"],
        ("氏名", "日付", "金額", "住所"),
        [("革屋町14番地", "新川市"), ("水車通り3番地", "青葉村")],
        "社外秘", ["削除済み", "個人情報"],
        "{:.2f}", "{y}年{m}月{d}日",
    ),
}  # fmt: skip

LATIN = ("en", "de", "fr", "es", "pt", "pl")
RTL = ("ar", "he")
SPACELESS = ("zh", "ja")
SHAPED = ("hi", "ar", "he")
"""Need a program that joins or reorders letters."""

TITLES = [
    "Minutes of the tenants meeting", "Invoice for garden work", "Notice of a rent change",
    "Report on the kitchen fire", "Staff list, night shift", "Letter to the insurance",
    "Claim after a road accident", "Interview notes", "Membership applications",
    "Medical certificate", "Offer for a used boat", "School trip, contact list",
]  # fmt: skip
"""More headings and sentences for the English files, which are the largest group."""

SAY = [
    "Dr {n} signed the certificate on Monday.",
    "I, {n}, agree to the terms above.",
    "The witness {n} saw a grey van.",
    "Attendees: {n}, two guests and the caretaker.",
    "According to {n}, the alarm failed twice.",
    "Account holder {n}; branch 14.",
    "Our client {n} rejects the offer.",
    "Ask for {n} (second floor) at the desk.",
]

FILL = [
    "Parking is free after six in the evening.",
    "Please answer within two weeks.",
    "The keys were returned in a sealed envelope.",
    "Both parties receive a signed copy.",
    "A deposit of ten percent is due at once.",
    "Children under six do not pay.",
]

LONG = [
    "The landlord explained that the lift had been out of order since the winter and that the repair would cost more than first expected.",
    "Several residents asked for a written report, and the chair agreed to put the question on the agenda of the next meeting.",
]
