# Рядки перекладів для перевірки власником (ES / EN / RU / CA)

Словники: `frontend/i18n/{es,en,ru,ca}.json` (~850 рядків кожен, іспанська — основна).
Листи: `backend/app/services/notifications.py`. Помилки API: коди з `backend/app/core/messages.py` → `errors.<code>` у словниках.
Повнота перевіряється автоматично: `cd backend && .venv/Scripts/python -m tests.test_i18n`.

Нижче — терміни, у природності або юридичній точності яких варто переконатися носію мови.

## Каталанська (`ca.json`)
1. `cat.plumbing`: **«Lampisteria»** — у Барселоні вживають і *Fontaneria*. Що природніше?
2. `cat.tiling`: **«Terres»** (для «Suelos»). Альтернатива: *Paviments*.
3. `admin.new_bans`, `admin.action.ban`, `tour.admin`: **«Baneig / Banejos / banejar»** — розмовний інтернет-термін; формальніше: *Suspensió / Bloqueig*.
4. `dash.confirm_done`: **«Confirmar acabada»**; `chat.step.done`: **«Acabada»** (про «obra», жін. рід).
5. `auth.welcome`: **«Benvingut/da»** — нейтральна форма через скісну риску; чи прийнятно?
6. `cookies.*`, `footer.cookies`: **«Galetes»** — офіційний термін; на сайтах часто лишають *Cookies*.
7. `count.job_word`: **«feina / feines»** — лічильник під картою («11 feines»); альтернатива: *obres*.
8. `chat.deal.request_title`: **«El client et demana aquest encàrrec»**; `chat.new_request`: **«Nou encàrrec»**.
9. `legal_note.banner`: «…preval la versió en castellà» + іспанська фраза в дужках (вимога тесту).

## Російська (`ru.json`)
1. Термінологія: «Obra» → **«Заказ»**, «Profesional» → **«Мастер»**, «Presupuesto» → **«Смета»**, «Propuesta» → **«Предложение»**.
2. `availability.available`: **«Свободен на этой неделе»** — чоловічий рід; нейтральніше: *«Есть время на этой неделе»*.
3. Системні повідомлення чату (`sys.*`): **«отметил(а)», «принял(а)», «отказался(-ась)»** — родові форми через дужки, бо стать невідома. Чи прийнятно?
4. `chat.seen`: **«был(а) {when}»** — те саме питання.
5. Множина (`count.*`, one/few/many): «1 заказ / 2 заказа / 5 заказов», «1 выполненный заказ / 5 выполненных заказов», «{n} открытая / открытые / открытых» (жалоба).
6. `admin.warnings_of_3`: **«{n}/3 предупреждений»** — з дробом відмінок «умовний»; альтернатива: *«Предупреждения: {n}/3»*.
7. `cat.carpentry`: **«Столярные работы»** — довше за інші пігулки; альтернатива: *«Столярка»* (розмовне).
8. `auth.accept_terms_html`: **«Я прочитал(а) и принимаю…»**.
9. `legal_note.banner`: «…преимущественную силу имеет версия на испанском языке» + іспанська фраза.

## Англійська (`en.json`)
1. «Presupuesto» → **«Estimate»** (кошторис орієнтовний, не контракт). Альтернатива: *Quote*.
2. `index.to_agree` / `post.budget_hint`: **«To be agreed»** — альтернатива: *Negotiable*.
3. `cat.tiling`: **«Flooring»**; британський варіант мови (lift, labour, personalised, `en-GB` для дат).
4. `admin.type_confirm`: **«Type CONFIRMAR»** — слово підтвердження навмисно лишилось іспанським (його перевіряє бекенд).

## Юридичні сторінки (`aviso-legal.html`, `privacidad.html`, `cookies.html`, `terminos.html`)
- Повний переклад EN / RU / CA у блоках `<div data-legal="…">`; показується блок поточної мови, іспанський — запасний.
- Зверху банер `legal_note.banner`: переклад + «En caso de discrepancia prevalece la versión en español.»
- **Перевірити юристу** разом з іспанським оригіналом. Назви розділів інтерфейсу в перекладах: EN «My account», RU «Мой аккаунт», CA «El meu compte».
- ⚠️ Політика cookies каже, що ObraMap не використовує localStorage для вподобань, але перемикач мови зберігає `obramap_lang` у localStorage (і `obramap_tour_done:*`). Це технічне сховище, яке запитав сам користувач; варто згадати його в політиці (оригінал і переклади).

## Що свідомо лишилось іспанською
- Тіло сторінки Google-попапа (видно частку секунди).
- Старі повідомлення чату, створені до цієї зміни (без `meta`).
- Слово підтвердження «CONFIRMAR» / «ELIMINAR».
