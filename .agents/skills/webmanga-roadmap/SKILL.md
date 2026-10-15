---
name: webmanga-roadmap
description: Read and maintain the MangaLibre Google Sheets roadmap when the user asks to add, find, update, prioritize, schedule, or summarize roadmap tasks.
---

# MangaLibre roadmap

Use the connected Google Drive / Google Sheets tools against this workbook:

- Spreadsheet ID: `1DPd0vHv4PBn2BgX8yhzxLJGZZsB4QK0y2sJg-6lhy1E`
- Spreadsheet URL: `https://docs.google.com/spreadsheets/d/1DPd0vHv4PBn2BgX8yhzxLJGZZsB4QK0y2sJg-6lhy1E/edit`
- Sheet: `Roadmap` (`sheetId: 665341691`)
- Header row: 11
- Task rows: 12-111

The columns are:

| Column | Meaning |
| --- | --- |
| A | Направление |
| B | Задача |
| C | Ожидаемый результат |
| D | Приоритет |
| E | Статус |
| F | Дата начала |
| G | Дедлайн |
| H | Оценка трудозатрат |
| I | Зависимости |
| J | Критерий готовности |
| K | Заметки |

## Operating rules

- Treat requests to inspect, list, filter, or summarize as read-only. Edit the sheet only when the user explicitly asks to add, update, move, schedule, or remove a task.
- Before reading task data, fetch current spreadsheet metadata and use the exact live sheet title. Before writing, read the target row with cell metadata so existing values, validation, formulas, notes, and formatting are preserved.
- Keep reads bounded to the task table. Do not scan the full 1000-row grid.
- Match existing tasks by column B. If more than one plausible task matches an update or deletion request, show the candidates and ask which one the user means.
- Never overwrite a populated row when adding a task. Use the first row in 12-111 whose task cell in column B is blank. If none is available, stop and explain that the maintained table range is full.
- Update only the fields requested or necessarily defaulted. Do not clear unspecified cells.
- Write dates in the sheet's existing human-readable format and do not invent deadlines, estimates, dependencies, or completion criteria.
- After every write, re-read the affected `A:K` row and report the final row number and key values.

## Allowed values and defaults

Priority in column D must be one of `Критический`, `Высокий`, `Средний`, or `Низкий`.

Status in column E must be one of `Запланировано`, `В работе`, `Заблокировано`, or `Готово`.

For a minimal request such as “добавь в roadmap задачу X”:

- put `X` in column B;
- default priority to `Средний`;
- default status to `Запланировано`;
- infer column A only when the direction is unambiguous from the request or repository context; otherwise leave it blank;
- leave all other unspecified fields blank.

Honor any explicit priority, status, direction, result, dates, estimate, dependencies, completion criterion, or notes supplied by the user. If the user gives a close synonym, normalize it to the allowed value and mention the normalization in the result.

## Changes with special care

- For “начать задачу” or equivalent, set status to `В работе`; set a start date only when the user provides one or explicitly asks to use today's date.
- For “завершить задачу”, set status to `Готово`; do not fabricate completion evidence or dates.
- For deletion, require an explicit request to delete and clear only the matched task row's `A:K` contents while retaining its formatting and validation. If the intent could mean cancellation rather than deletion, ask before changing it.
- Do not alter the summary formulas in rows 5-9, the header row, validation rules, conditional formatting, frozen rows/columns, or sheet layout unless the user explicitly asks for a structural roadmap change.

Use ordinary concise language in the final response. The user does not need to know Google Sheets API operation names.
