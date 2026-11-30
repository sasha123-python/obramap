# Рядки перекладів для перевірки власником (ES / EN / RU / CA)

Нижче перелік термінів і фраз, у природності або юридичній точності яких варто переконатися носію мови:

## Каталанська (`frontend/i18n/ca.json` та `backend/app/services/notifications.py`)
1. `cat.plumbing`: **"Lampisteria"** — у Барселоні часто вживають *Lampisteria* (електрика+сантехніка) або *Fontaneria*. Перевірити, чи краще *Lampisteria* чи *Fontaneria*.
2. `cat.tiling`: **"Terres"** — переклад для «Suelos» (укладання підлоги/плитки). Альтернатива: *Paviments i rajoles*.
3. `admin.new_bans`: **"Banejos"** — розмовний інтернет-термін; більш формальний варіант: *Suspensions* або *Bloquejos*.
4. `tour.admin[1].body`: **«baneig automàtic» / «baneja/desbaneja»** — перевірити чи підходить неформальний стиль або краще *suspensió automàtica*.
5. `dash.confirm_done`: **"Confirmar acabat"** — альтернатива: *Confirmar finalització*.

## Англійська (`frontend/i18n/en.json` та `backend/app/services/notifications.py`)
1. `index.send_quote` / `dash.quotes`: перекладено як **"Estimate / Estimates"** (бо це безкоштовна платформа і кошторис орієнтовний, не зобов'язуючий контракт). Альтернатива: *Quote / Quotes*.
2. `index.to_agree` / `post.budget_hint`: **"To be agreed"** — альтернатива: *Negotiable*.
3. `cat.tiling`: **"Flooring & Tiling"** — ширше за «Suelos», але точніше для англомовних.

## Російська (`frontend/i18n/ru.json` та `backend/app/services/notifications.py`)
1. `index.jobs` / `dash.my_jobs`: перекладено як **«Заказы»** (замість буквального «Работы» — природніше для ремонтного маркетплейсу).
2. `index.send_quote`: **«Отправить предложение»** (альтернатива: *Отправить смету*).
3. `availability.available`: **«Свободен на этой неделе»** — перевірити чи підходить чоловічий рід за замовчуванням або краще нейтральне *«Есть свободные окна на этой неделе»*.

## Юридичні сторінки (`aviso-legal.html`, `privacidad.html`, `cookies.html`, `terminos.html`)
- Основний текст залишено іспанською (юрисдикція Іспанії, LSSI-CE / RGPD).
- При виборі EN / RU / CA зверху сторінки автоматично з'являється банер із приміткою:
  `En caso de discrepancia prevalece la versión en español.`
