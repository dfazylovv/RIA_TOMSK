import re
import json
import time
import random
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse, urljoin

import pandas as pd
import requests
from bs4 import BeautifulSoup




BASE_DIR = Path(__file__).resolve().parent

INPUT_FILE = BASE_DIR / "news_links_2026.csv"
OUTPUT_CSV = BASE_DIR / "news_2026_full.csv"
OUTPUT_EXCEL = BASE_DIR / "news_2026_full.xlsx"
ERROR_FILE = BASE_DIR / "parser_errors.csv"
PROGRESS_FILE = BASE_DIR / "processed_urls.txt"

START_DATE = date(2026, 1, 1)
END_DATE = date.today()

SAVE_EVERY = 20
DELAY_MIN = 1.5
DELAY_MAX = 2.5

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"
}

COLUMNS = [
    "id", "Заголовок", "Подзаголовок", "Категория", "Теги",
    "Автор", "Дата публикации", "Дата изменения", "Год", "Месяц",
    "День недели", "Время публикации", "Текст", "Количество символов",
    "Количество слов", "Количество абзацев", "Количество предложений",
    "Описание", "Ключевые слова", "Изображение", "Тип страницы",
    "URL", "Канонический URL", "Дата в URL", "Домен"
]

session = requests.Session()
session.headers.update(HEADERS)




def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def meta(soup, name=None, prop=None):
    attrs = {"property": prop} if prop else {"name": name}
    tag = soup.find("meta", attrs=attrs)
    return clean(tag.get("content")) if tag else ""


def parse_datetime(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def json_ld(soup):
    objects = []

    def collect(item):
        if isinstance(item, dict):
            objects.append(item)
            for value in item.values():
                if isinstance(value, (dict, list)):
                    collect(value)
        elif isinstance(item, list):
            for value in item:
                collect(value)

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            collect(json.loads(script.string or script.get_text()))
        except (json.JSONDecodeError, TypeError):
            pass

    return objects


def json_value(objects, *keys):
    for obj in objects:
        for key in keys:
            value = obj.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict) and value.get("name"):
                return clean(value["name"])
            if isinstance(value, list):
                result = [
                    clean(x.get("name") if isinstance(x, dict) else x)
                    for x in value
                ]
                result = [x for x in result if x]
                if result:
                    return "; ".join(result)
    return ""




def parse_article(url):
    response = session.get(url, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")
    structured = json_ld(soup)

    # Отсекаем страницы, которые не являются обычными статьями.
    if not soup.select_one("article.article"):
        return None, "Страница не является обычной статьёй"

    title_tag = soup.select_one("h1.article-title")
    body = soup.select_one("div.article-body")

    if not title_tag or not body:
        return None, "Не найден заголовок или текст"

    title = clean(title_tag.get_text(" ", strip=True))

    paragraphs = []
    for element in body.find_all(["p", "h2", "h3"]):
        if element.find_parent("aside", class_="article-inject"):
            continue
        value = clean(element.get_text(" ", strip=True))
        if value:
            paragraphs.append(value)

    full_text = "\n".join(paragraphs)
    if len(full_text) < 50:
        return None, "Слишком короткий текст статьи"

    published = (
        meta(soup, prop="article:published_time")
        or json_value(structured, "datePublished")
    )
    published_dt = parse_datetime(published)

    if not published_dt:
        return None, "Не найдена дата публикации"

    published_date = published_dt.date()
    if not START_DATE <= published_date <= END_DATE:
        return None, "Дата публикации вне периода 2026 года"

    modified = (
        meta(soup, prop="article:modified_time")
        or json_value(structured, "dateModified")
    )

    author = meta(soup, name="author") or json_value(
        structured, "author", "creator"
    )

    category = json_value(structured, "articleSection", "section")
    if not category:
        for selector in (
            ".article__category", ".article-category",
            ".article-header__category", ".article-rubric",
            ".article__rubric"
        ):
            element = soup.select_one(selector)
            if element and clean(element.get_text(" ", strip=True)):
                category = clean(element.get_text(" ", strip=True))
                break

    tags = [
        clean(tag.get("content"))
        for tag in soup.find_all("meta", property="article:tag")
        if clean(tag.get("content"))
    ]
    if not tags:
        keywords_meta = meta(soup, name="keywords")
        if keywords_meta:
            tags = [x.strip() for x in keywords_meta.split(",") if x.strip()]
    tags = "; ".join(dict.fromkeys(tags))

    subtitle_tag = body.select_one("p.subHead")
    subtitle = clean(subtitle_tag.get_text(" ", strip=True)) if subtitle_tag else ""

    description = meta(soup, name="description") or meta(soup, prop="og:description")
    keywords = meta(soup, name="keywords")

    image = meta(soup, prop="og:image")
    if not image:
        image = json_value(structured, "image", "thumbnailUrl")
    image = urljoin(url, image) if image else ""

    words = re.findall(r"\b[\w-]+\b", full_text, flags=re.UNICODE)
    sentences = [
        x for x in re.split(r"[.!?]+", full_text) if x.strip()
    ]

    parsed = urlparse(url)
    canonical_tag = soup.find("link", rel="canonical")
    canonical = urljoin(url, canonical_tag.get("href", "")) if canonical_tag else ""

    url_date_match = re.search(r"/(\d{8})/", parsed.path)
    url_date = url_date_match.group(1) if url_date_match else ""

    weekdays = [
        "Понедельник", "Вторник", "Среда", "Четверг",
        "Пятница", "Суббота", "Воскресенье"
    ]

    return {
        "id": 0,
        "Заголовок": title,
        "Подзаголовок": subtitle,
        "Категория": category,
        "Теги": tags,
        "Автор": author,
        "Дата публикации": published_dt.isoformat(),
        "Дата изменения": modified,
        "Год": published_date.year,
        "Месяц": published_date.month,
        "День недели": weekdays[published_date.weekday()],
        "Время публикации": published_dt.strftime("%H:%M:%S"),
        "Текст": full_text,
        "Количество символов": len(full_text),
        "Количество слов": len(words),
        "Количество абзацев": len(paragraphs),
        "Количество предложений": len(sentences),
        "Описание": description,
        "Ключевые слова": keywords,
        "Изображение": image,
        "Тип страницы": meta(soup, prop="og:type") or "article",
        "URL": url,
        "Канонический URL": canonical,
        "Дата в URL": url_date,
        "Домен": parsed.netloc
    }, None




def load_links():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(f"Не найден файл: {INPUT_FILE}")

    df = pd.read_csv(INPUT_FILE, encoding="utf-8-sig", sep=None, engine="python")
    link_column = next(
        (c for c in df.columns if clean(c).lower() in ("ссылка", "url", "link")),
        None
    )
    if link_column is None:
        raise ValueError(f"В CSV нет столбца со ссылками. Найдены: {list(df.columns)}")

    links = df[link_column].dropna().astype(str).str.strip().drop_duplicates()

    return [
        url if url.startswith("http") else urljoin("https://www.riatomsk.ru", url)
        for url in links
        if urlparse(url if url.startswith("http") else urljoin(
            "https://www.riatomsk.ru", url
        )).path.startswith("/article/")
    ]


def load_previous():
    records, processed = [], set()

    if OUTPUT_CSV.exists():
        try:
            df = pd.read_csv(OUTPUT_CSV, encoding="utf-8-sig", sep=";")
            if "URL" in df.columns:
                df = df.dropna(subset=["URL"])
                records = df.to_dict("records")
                processed.update(df["URL"].astype(str))
        except Exception as error:
            print("Не удалось загрузить прежний CSV:", error)


    if PROGRESS_FILE.exists():
        processed.update(
            line.strip() for line in PROGRESS_FILE.read_text(
                encoding="utf-8"
            ).splitlines() if line.strip()
        )

    return records, processed


def save(records, errors, processed):

    for number, record in enumerate(records, start=1):
        record["id"] = number

    pd.DataFrame(records, columns=COLUMNS).to_csv(
        OUTPUT_CSV, index=False, encoding="utf-8-sig", sep=";"
    )
    pd.DataFrame(errors, columns=["URL", "Ошибка"]).to_csv(
        ERROR_FILE, index=False, encoding="utf-8-sig", sep=";"
    )
    PROGRESS_FILE.write_text(
        "\\n".join(sorted(processed)), encoding="utf-8"
    )

    # В Excel ограничение на длину одной ячейки — 32767 символов.
    excel_df = pd.DataFrame(records, columns=COLUMNS)
    if "Текст" in excel_df.columns:
        excel_df["Текст"] = excel_df["Текст"].astype(str).str.slice(0, 32000)
    excel_df.to_excel(OUTPUT_EXCEL, index=False, engine="openpyxl")




def main():
    print("=" * 60)
    print("ПАРСЕР НОВОСТЕЙ РИА ТОМСК — ПОЛНЫЙ СБОР")
    print("=" * 60)

    try:
        links = load_links()
    except Exception as error:
        print("Ошибка входного файла:", error)
        return

    records, processed = load_previous()
    errors = []

    print("Ссылок на статьи в CSV:", len(links))
    print("Уже собрано ранее:", len(processed))
    print("Осталось проверить:", sum(url not in processed for url in links))

    success = skipped = failed = checked = 0

    for index, url in enumerate(links, start=1):
        if url in processed:
            continue

        print(f"\n[{index}/{len(links)}] {url}")

        try:
            article, reason = parse_article(url)

            if article is None:
                print("Пропуск:", reason)
                skipped += 1
                # Такие страницы повторно проверять не требуется.
                processed.add(url)
            else:
                records.append(article)
                processed.add(url)
                success += 1
                print("Добавлено:", article["Заголовок"])
                print("Дата:", article["Дата публикации"])
                print("Слов:", article["Количество слов"])

        except requests.RequestException as error:
            failed += 1
            errors.append({"URL": url, "Ошибка": str(error)})
            print("Ошибка запроса:", error)

        except Exception as error:
            failed += 1
            errors.append({"URL": url, "Ошибка": str(error)})
            print("Ошибка обработки:", error)

        checked += 1

        if checked % SAVE_EVERY == 0:
            save(records, errors, processed)
            print(f"Промежуточно сохранено статей: {len(records)}")

        time.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

    save(records, errors, processed)

    print("\n" + "=" * 60)
    print("СБОР ЗАВЕРШЁН")
    print("=" * 60)
    print("Успешно добавлено за запуск:", success)
    print("Пропущено:", skipped)
    print("Ошибок:", failed)
    print("Всего статей в корпусе:", len(records))
    print("CSV:", OUTPUT_CSV)
    print("Excel:", OUTPUT_EXCEL)
    print("Ошибки:", ERROR_FILE)


if __name__ == "__main__":
    main()
