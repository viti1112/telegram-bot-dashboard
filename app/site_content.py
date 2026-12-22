"""Texts of the public pages. {name} is replaced with the configured site name."""

from __future__ import annotations

PAGE_SLUGS = ("", "features", "demo", "privacy")

CONTENT: dict[str, dict] = {
    "ru": {
        "nav": {"features": "Возможности", "demo": "Заявка на демо", "privacy": "Конфиденциальность", "login": "Войти"},
        "cta": "Получить демо",
        "footer": "CRM для продаж через Telegram-ботов.",
        "pages": {
            "": {
                "title": "{name}: CRM для Telegram-ботов и продаж",
                "description": "CRM для команды, которая продаёт через Telegram: заявки из бота и с сайта, контакты, сделки, задачи и аналитика ботов в одном месте.",
                "h1": "CRM для продаж через Telegram",
                "lead": "Заявки из бота и с сайта попадают в общую базу. Команда ведёт сделки по этапам, ставит задачи и видит, как работают боты.",
            },
            "features": {
                "title": "Возможности {name}: контакты, сделки, задачи",
                "description": "Что умеет CRM: приём заявок из Telegram-бота, карточки клиентов, воронка сделок, задачи, роли сотрудников и аналитика ботов.",
                "h1": "Что входит в CRM",
                "lead": "Только то, что нужно небольшой команде продаж.",
            },
            "demo": {
                "title": "Заявка на демонстрацию CRM {name}",
                "description": "Оставьте контакт, и мы покажем, как CRM принимает заявки из Telegram-бота и ведёт их по воронке продаж.",
                "h1": "Заявка на демонстрацию",
                "lead": "Укажите email, телефон или Telegram, чтобы мы могли ответить.",
            },
            "privacy": {
                "title": "Политика конфиденциальности {name}",
                "description": "Какие данные собирает сайт и CRM, зачем они нужны, как долго хранятся и как попросить их удалить.",
                "h1": "Конфиденциальность",
                "lead": "Коротко о том, какие данные мы получаем и что с ними делаем.",
            },
        },
        "features": [
            ("Заявки из Telegram и с сайта", "Бот передаёт контакт, когда человек сам решил его оставить. Повторная заявка добавляется в историю, а не создаёт дубль."),
            ("Карточка клиента", "Контакты, теги, ответственный и история звонков, сообщений, встреч и заметок. Поиск по всем полям."),
            ("Воронка сделок", "Этапы от новой заявки до выигранной сделки, суммы в EUR, USD и рублях, итоги по каждому этапу."),
            ("Задачи", "Сроки и ответственные, просроченные задачи выделяются сразу."),
            ("Команда и роли", "Администратор управляет доступом и удалением данных, менеджеры работают с клиентами."),
            ("Аналитика ботов", "Статус ботов, конверсия после /start, активные пользователи, удержание и ошибки — на псевдонимах."),
        ],
        "steps_title": "Как это работает",
        "steps": [
            "Человек пишет боту или заполняет форму на сайте и соглашается на связь.",
            "Контакт появляется в CRM с указанием источника.",
            "Менеджер заводит сделку, ставит задачу и ведёт клиента по этапам.",
        ],
        "faq_title": "Частые вопросы",
        "faq": [
            ("Нужно ли переписывать бота?", "Нет. Бот отправляет события и заявки обычными HTTP-запросами, язык и библиотека не важны."),
            ("Где хранятся данные?", "В вашей базе PostgreSQL: CRM разворачивается на вашем сервере через Docker Compose."),
            ("Что видит аналитика о пользователях бота?", "Только псевдонимы. Имя и контакт появляются в CRM, лишь когда человек сам их передал."),
            ("Можно ли выгрузить или удалить контакты?", "Да. Контакты выгружаются в CSV, а администратор может удалить человека вместе с историей."),
        ],
        "form": {"name": "Ваше имя", "company": "Компания", "email": "Email", "phone": "Телефон", "telegram": "Telegram (без @)", "message": "Что хотите увидеть", "consent": "Согласен на обработку этих данных, чтобы со мной связались", "submit": "Отправить заявку", "sent": "Спасибо, заявка принята.", "error": "Проверьте поля: нужны имя, способ связи и согласие.", "limited": "Слишком много заявок. Попробуйте позже."},
        "privacy": [
            ("Что мы получаем", "Имя, компанию, email, телефон, имя в Telegram и текст сообщения, которые вы сами указали в форме или передали боту."),
            ("Зачем", "Чтобы ответить на заявку и вести переписку о ней."),
            ("Аналитика ботов", "События ботов связаны с псевдонимом, а не с вашим Telegram ID, и хранятся 30 дней."),
            ("Cookie", "Используются только технические cookie: защита форм, вход сотрудников и выбор языка. Рекламных и сторонних трекеров нет."),
            ("Хранение и удаление", "Заявка хранится, пока нужна для общения с вами. Вы можете попросить показать или удалить свои данные."),
        ],
        "contact": "Связь по вопросам данных",
    },
    "en": {
        "nav": {"features": "Features", "demo": "Request a demo", "privacy": "Privacy", "login": "Sign in"},
        "cta": "Get a demo",
        "footer": "A CRM for selling through Telegram bots.",
        "pages": {
            "": {
                "title": "{name}: a CRM for Telegram bots and sales",
                "description": "A CRM for teams that sell through Telegram: leads from your bot and website, contacts, deals, tasks and bot analytics in one place.",
                "h1": "The CRM for selling through Telegram",
                "lead": "Requests from your bot and website land in one database. Your team moves deals through stages, sets tasks and watches bot health.",
            },
            "features": {
                "title": "{name} features: contacts, deals and tasks",
                "description": "What the CRM does: lead intake from a Telegram bot, client records, a deal pipeline, tasks, team roles and bot analytics.",
                "h1": "What the CRM includes",
                "lead": "Just what a small sales team needs.",
            },
            "demo": {
                "title": "Request a demo of the {name} CRM",
                "description": "Leave your contact and we will show how the CRM takes requests from a Telegram bot and moves them through a sales pipeline.",
                "h1": "Request a demo",
                "lead": "Give an email, phone or Telegram name so we can reply.",
            },
            "privacy": {
                "title": "{name} privacy policy",
                "description": "Which data the website and CRM collect, why it is needed, how long it is kept and how to ask for it to be deleted.",
                "h1": "Privacy",
                "lead": "What we receive and what we do with it, in short.",
            },
        },
        "features": [
            ("Leads from Telegram and the web", "Your bot sends a contact when a person chooses to share it. A repeat request joins their history instead of creating a duplicate."),
            ("Client records", "Contact details, tags, an owner and a history of calls, messages, meetings and notes, searchable by any field."),
            ("Deal pipeline", "Stages from new request to won deal, amounts in EUR, USD or RUB, totals for each stage."),
            ("Tasks", "Due dates and assignees, with overdue work highlighted."),
            ("Team and roles", "Administrators control access and data deletion; managers work with clients."),
            ("Bot analytics", "Bot status, conversion after /start, active users, retention and errors, based on pseudonyms."),
        ],
        "steps_title": "How it works",
        "steps": [
            "A person writes to your bot or fills in the website form and agrees to be contacted.",
            "The contact appears in the CRM with its source.",
            "A manager opens a deal, sets a task and moves the client through the stages.",
        ],
        "faq_title": "Frequently asked questions",
        "faq": [
            ("Do I need to rewrite my bot?", "No. The bot sends events and leads as ordinary HTTP requests, in any language or library."),
            ("Where is the data stored?", "In your own PostgreSQL database: the CRM runs on your server with Docker Compose."),
            ("What does analytics know about bot users?", "Only pseudonyms. A name and contact reach the CRM only when a person shares them."),
            ("Can contacts be exported or deleted?", "Yes. Contacts export to CSV, and an administrator can delete a person together with their history."),
        ],
        "form": {"name": "Your name", "company": "Company", "email": "Email", "phone": "Phone", "telegram": "Telegram (without @)", "message": "What would you like to see", "consent": "I agree to the processing of this data so that I can be contacted", "submit": "Send request", "sent": "Thank you, your request was received.", "error": "Check the fields: a name, a way to reply and consent are required.", "limited": "Too many requests. Please try later."},
        "privacy": [
            ("What we receive", "The name, company, email, phone, Telegram name and message that you enter in the form or share with the bot."),
            ("Why", "To answer your request and continue that conversation."),
            ("Bot analytics", "Bot events are tied to a pseudonym rather than your Telegram ID and are kept for 30 days."),
            ("Cookies", "Only technical cookies are used: form protection, staff sign-in and language choice. There are no advertising or third-party trackers."),
            ("Retention and deletion", "A request is kept while it is needed to deal with you. You can ask to see or delete your data."),
        ],
        "contact": "Data requests",
    },
}
