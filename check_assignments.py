#!/usr/bin/env python3
"""
Course Assignment Checker for eee2.rakuno.ac.jp (Moodle LMS)
"""

import sys
import os
import requests
from bs4 import BeautifulSoup
from datetime import datetime
import json
import re
from urllib.parse import urljoin, urlparse, parse_qs

BASE_URL = "https://eee2.rakuno.ac.jp"
LOGIN_URL = f"{BASE_URL}/login/index.php"
DASHBOARD_URL = f"{BASE_URL}/my/"

USERNAME = os.environ.get("MOODLE_USER", "s22653008")
PASSWORD = os.environ.get("MOODLE_PASS", "qwvjYPBH")


def create_session():
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    })
    return session


def login(session: requests.Session) -> bool:
    """Log in to Moodle and return True on success."""
    print(f"[*] ログインページを取得中: {LOGIN_URL}")
    try:
        resp = session.get(LOGIN_URL, timeout=30)
        resp.raise_for_status()
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 403:
            print(f"[!] アクセスが拒否されました (403 Forbidden)")
            print(f"    ※ このサイトは大学ネットワーク内からのみアクセス可能な場合があります。")
            print(f"    ※ 大学のWi-FiまたはVPN経由でこのスクリプトを実行してください。")
        else:
            print(f"[!] ログインページの取得に失敗しました: {e}")
        return False
    except requests.RequestException as e:
        print(f"[!] ログインページの取得に失敗しました: {e}")
        return False

    soup = BeautifulSoup(resp.text, "lxml")

    # Extract logintoken (CSRF token)
    token_input = soup.find("input", {"name": "logintoken"})
    logintoken = token_input["value"] if token_input else ""

    payload = {
        "username": USERNAME,
        "password": PASSWORD,
        "logintoken": logintoken,
        "anchor": "",
    }

    print(f"[*] ログイン試行中 (ユーザー: {USERNAME})")
    try:
        resp = session.post(LOGIN_URL, data=payload, timeout=30, allow_redirects=True)
        resp.raise_for_status()
    except requests.RequestException as e:
        print(f"[!] ログインリクエストに失敗しました: {e}")
        return False

    # Check if login succeeded by looking for logout link or user menu
    soup = BeautifulSoup(resp.text, "lxml")
    if soup.find("a", href=re.compile(r"logout")) or soup.find(
        "div", class_=re.compile(r"usermenu|userbutton")
    ):
        print("[+] ログイン成功!")
        return True

    # Additional check: no login form on page means we're logged in
    if not soup.find("input", {"name": "logintoken"}):
        print("[+] ログイン成功!")
        return True

    # Check for error messages
    error = soup.find(class_=re.compile(r"alert-danger|loginerrors|error"))
    if error:
        print(f"[!] ログイン失敗: {error.get_text(strip=True)}")
    else:
        print("[!] ログイン結果を確認できませんでした（ネットワークアクセス制限の可能性）")
    return False


def get_enrolled_courses(session: requests.Session) -> list[dict]:
    """Retrieve list of enrolled courses."""
    print(f"\n[*] 受講コース一覧を取得中...")
    courses = []

    # Try dashboard first
    for url in [DASHBOARD_URL, f"{BASE_URL}/my/courses.php"]:
        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            # Look for course links
            for link in soup.find_all("a", href=re.compile(r"/course/view\.php\?id=\d+")):
                course_id_match = re.search(r"id=(\d+)", link["href"])
                if not course_id_match:
                    continue
                course_id = course_id_match.group(1)
                name = link.get_text(strip=True)
                if name and course_id not in [c["id"] for c in courses]:
                    courses.append({
                        "id": course_id,
                        "name": name,
                        "url": urljoin(BASE_URL, link["href"]),
                    })

            if courses:
                break
        except requests.RequestException:
            continue

    # Fallback: try the enrol/index.php or site courses
    if not courses:
        try:
            resp = session.get(f"{BASE_URL}/course/index.php", timeout=30)
            soup = BeautifulSoup(resp.text, "lxml")
            for link in soup.find_all("a", href=re.compile(r"/course/view\.php\?id=\d+")):
                course_id_match = re.search(r"id=(\d+)", link["href"])
                if not course_id_match:
                    continue
                course_id = course_id_match.group(1)
                name = link.get_text(strip=True)
                if name and course_id not in [c["id"] for c in courses]:
                    courses.append({
                        "id": course_id,
                        "name": name,
                        "url": urljoin(BASE_URL, link["href"]),
                    })
        except requests.RequestException:
            pass

    return courses


def get_assignments_for_course(session: requests.Session, course: dict) -> list[dict]:
    """Get assignments for a specific course."""
    assignments = []
    assign_index_url = f"{BASE_URL}/mod/assign/index.php?id={course['id']}"

    try:
        resp = session.get(assign_index_url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        # Find assignment table rows
        rows = soup.find_all("tr")
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 2:
                continue

            name_cell = row.find("a", href=re.compile(r"/mod/assign/view\.php\?id=\d+"))
            if not name_cell:
                continue

            assign_name = name_cell.get_text(strip=True)
            assign_url = urljoin(BASE_URL, name_cell["href"])
            assign_id_match = re.search(r"id=(\d+)", name_cell["href"])
            assign_id = assign_id_match.group(1) if assign_id_match else None

            # Try to get due date from table cells
            due_date = None
            for cell in cells:
                text = cell.get_text(strip=True)
                if re.search(r"\d{4}年|\d{4}/\d{2}/\d{2}|\d{2}/\d{2}/\d{4}", text):
                    due_date = text
                    break

            assignments.append({
                "name": assign_name,
                "url": assign_url,
                "id": assign_id,
                "due_date": due_date,
                "status": None,
            })

    except requests.RequestException as e:
        print(f"  [!] {course['name']}: 課題一覧の取得に失敗 ({e})")
        return assignments

    # Also scrape the course page for any missed assignments
    try:
        resp = session.get(course["url"], timeout=30)
        soup = BeautifulSoup(resp.text, "lxml")

        for link in soup.find_all("a", href=re.compile(r"/mod/assign/view\.php\?id=\d+")):
            assign_id_match = re.search(r"id=(\d+)", link["href"])
            if not assign_id_match:
                continue
            assign_id = assign_id_match.group(1)
            if assign_id in [a["id"] for a in assignments]:
                continue
            assign_name = link.get_text(strip=True)
            if assign_name:
                assignments.append({
                    "name": assign_name,
                    "url": urljoin(BASE_URL, link["href"]),
                    "id": assign_id,
                    "due_date": None,
                    "status": None,
                })
    except requests.RequestException:
        pass

    return assignments


def get_assignment_detail(session: requests.Session, assignment: dict) -> dict:
    """Fetch due date and submission status from assignment detail page."""
    try:
        resp = session.get(assignment["url"], timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        # Look for due date in summary table
        for row in soup.find_all("tr"):
            header = row.find("td", class_=re.compile(r"cell c0|header|bold"))
            if not header:
                header = row.find("th")
            if not header:
                continue
            header_text = header.get_text(strip=True)
            if re.search(r"締め切り|期限|Due|due", header_text, re.IGNORECASE):
                value_cell = row.find_all("td")[-1]
                assignment["due_date"] = value_cell.get_text(strip=True)

        # Look for submission status
        for row in soup.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 2:
                continue
            header_text = cells[0].get_text(strip=True)
            if re.search(r"提出状況|Submission status|提出", header_text, re.IGNORECASE):
                assignment["status"] = cells[1].get_text(strip=True)
                break

        # Also check for grading status
        grade_info = soup.find(class_=re.compile(r"gradingform|feedback|grade"))
        if grade_info and not assignment.get("status"):
            assignment["status"] = grade_info.get_text(strip=True)[:80]

    except requests.RequestException:
        pass

    return assignment


def print_results(courses_with_assignments: list[dict]):
    """Pretty-print all courses and their assignments."""
    now = datetime.now()
    print("\n" + "=" * 70)
    print(f"  課題確認レポート - {now.strftime('%Y年%m月%d日 %H:%M')}")
    print("=" * 70)

    total_assignments = 0
    courses_with_tasks = 0

    for course in courses_with_assignments:
        assignments = course.get("assignments", [])
        total_assignments += len(assignments)
        if assignments:
            courses_with_tasks += 1

        print(f"\n【コース】 {course['name']}")
        print(f"  URL: {course['url']}")

        if not assignments:
            print("  → 課題なし（または取得できませんでした）")
            continue

        print(f"  課題数: {len(assignments)}")
        for i, a in enumerate(assignments, 1):
            print(f"\n  [{i}] {a['name']}")
            print(f"       URL: {a['url']}")
            if a.get("due_date"):
                print(f"       締切: {a['due_date']}")
            else:
                print(f"       締切: 情報なし")
            if a.get("status"):
                print(f"       状態: {a['status']}")

    print("\n" + "=" * 70)
    print(f"  コース数: {len(courses_with_assignments)}  |  "
          f"課題あり: {courses_with_tasks}  |  "
          f"総課題数: {total_assignments}")
    print("=" * 70 + "\n")


def save_results(courses_with_assignments: list[dict], output_file: str = "assignments.json"):
    """Save results to JSON file."""
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(courses_with_assignments, f, ensure_ascii=False, indent=2)
    print(f"[+] 結果を {output_file} に保存しました")


def main():
    fetch_details = "--details" in sys.argv or "-d" in sys.argv
    save_json = "--save" in sys.argv or "-s" in sys.argv

    session = create_session()

    if not login(session):
        print("\n[!] ログインに失敗しました。終了します。")
        sys.exit(1)

    courses = get_enrolled_courses(session)
    if not courses:
        print("[!] コースが見つかりませんでした。ダッシュボードを確認してください。")
        sys.exit(1)

    print(f"[+] {len(courses)} コースを発見しました")

    courses_with_assignments = []
    for course in courses:
        print(f"  → 課題取得中: {course['name']}")
        assignments = get_assignments_for_course(session, course)

        if fetch_details:
            detailed = []
            for a in assignments:
                detailed.append(get_assignment_detail(session, a))
            assignments = detailed

        course["assignments"] = assignments
        courses_with_assignments.append(course)

    print_results(courses_with_assignments)

    if save_json:
        save_results(courses_with_assignments)


if __name__ == "__main__":
    main()
