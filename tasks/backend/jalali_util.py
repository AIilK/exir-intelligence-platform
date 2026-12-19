"""Pure-Python accurate Jalali (Persian/Shamsi) <-> Gregorian calendar utilities."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Tuple

JALALI_MONTH_NAMES_FA: tuple[str, ...] = (
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
)

JALALI_WEEKDAY_NAMES_FA: tuple[str, ...] = (
    "شنبه",
    "یکشنبه",
    "دوشنبه",
    "سه‌شنبه",
    "چهارشنبه",
    "پنجشنبه",
    "جمعه",
)

# Iran Standard Time (IRST = UTC+03:30)
IRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def is_jalali_leap(jy: int) -> bool:
    """Return True if Jalali year `jy` is a leap year (30 Esfand)."""
    # Standard 33-year / Kazimierz Borkowski-style modular check (accurate 1200-1500+ SH)
    breaks = (
        -61, 9, 38, 199, 426, 686, 756, 818, 1111, 1181,
        1210, 1635, 2060, 2097, 2192, 2262, 2324, 2394, 2456, 3178,
    )
    bl = len(breaks)
    gy = jy + 621
    leap_j = -14
    jp = breaks[0]
    jump = 0
    for i in range(1, bl):
        jm = breaks[i]
        jump = jm - jp
        if jy < jm:
            break
        leap_j += (jump // 33) * 8 + ((jump % 33) // 4)
        jp = jm
    n = jy - jp
    leap_j += (n // 33) * 8 + (((n % 33) + 3) // 4)
    if (jump % 33) == 4 and (jump - n) == 4:
        leap_j += 1
    leap_g = (gy // 4) - ((((gy // 100) + 1) * 3) // 4) - 150
    march = 20 + leap_j - leap_g
    # If next year's march is shifted, or standard remainder check:
    if jump - n < 6:
        n = n - jump + ((jump + 4) // 33) * 33
    leap = (((n + 1) % 33) - 1) % 4
    if leap == -1:
        leap = 4
    _ = march  # kept for clarity of algorithm
    return leap == 0


def jalali_month_days(jy: int, jm: int) -> int:
    """Return the number of days in Jalali month `jm` (1..12) of year `jy`."""
    if jm < 1 or jm > 12:
        raise ValueError(f"Invalid Jalali month: {jm}")
    if jm <= 6:
        return 31
    if jm <= 11:
        return 30
    return 30 if is_jalali_leap(jy) else 29


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> Tuple[int, int, int]:
    """Convert Gregorian (year, month, day) to Jalali (year, month, day)."""
    g_d_m = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        355666
        + (365 * gy)
        + ((gy2 + 3) // 4)
        - ((gy2 + 99) // 100)
        + ((gy2 + 399) // 400)
        + gd
        + g_d_m[gm - 1]
    )
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    return (jy, jm, jd)


def jalali_to_gregorian(jy: int, jm: int, jd: int) -> Tuple[int, int, int]:
    """Convert Jalali (year, month, day) to Gregorian (year, month, day)."""
    jy += 1595
    days = (
        -355668
        + (365 * jy)
        + ((jy // 33) * 8)
        + (((jy % 33) + 3) // 4)
        + jd
        + ((jm - 1) * 31 if jm < 7 else ((jm - 7) * 30) + 186)
    )
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = (
        0,
        31,
        29 if ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) else 28,
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    )
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return (gy, gm, gd)


def parse_jalali(jdate_str: str) -> Tuple[int, int, int]:
    """Parse 'YYYY/MM/DD' or 'YYYY-MM-DD' into (jy, jm, jd)."""
    cleaned = jdate_str.strip().replace("-", "/")
    parts = cleaned.split("/")
    if len(parts) != 3:
        raise ValueError(f"Invalid Jalali date string: {jdate_str!r}")
    jy, jm, jd = int(parts[0]), int(parts[1]), int(parts[2])
    max_d = jalali_month_days(jy, jm)
    if jd < 1 or jd > max_d:
        raise ValueError(f"Invalid Jalali day {jd} for {jy}/{jm:02d}")
    return (jy, jm, jd)


def format_jalali(jy: int, jm: int, jd: int, with_month_name: bool = False) -> str:
    """Format Jalali date as 'YYYY/MM/DD' or 'DD ماه YYYY'."""
    if with_month_name:
        month_name = JALALI_MONTH_NAMES_FA[jm - 1]
        return f"{jd} {month_name} {jy}"
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def jalali_to_iso(jdate_str: str) -> str:
    """Convert a Jalali date string 'YYYY/MM/DD' to Gregorian ISO 'YYYY-MM-DD'."""
    jy, jm, jd = parse_jalali(jdate_str)
    gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
    return f"{gy:04d}-{gm:02d}-{gd:02d}"


def iso_to_jalali(iso_str: str) -> str:
    """Convert a Gregorian ISO date/datetime string to 'YYYY/MM/DD' Jalali."""
    d_part = iso_str.strip()[:10]
    g_date = date.fromisoformat(d_part)
    jy, jm, jd = gregorian_to_jalali(g_date.year, g_date.month, g_date.day)
    return format_jalali(jy, jm, jd)


def today_jalali() -> str:
    """Return today's date in Iran timezone as 'YYYY/MM/DD' Jalali."""
    now_ir = datetime.now(IRAN_TZ).date()
    jy, jm, jd = gregorian_to_jalali(now_ir.year, now_ir.month, now_ir.day)
    return format_jalali(jy, jm, jd)


def today_iso() -> str:
    """Return today's date in Iran timezone as 'YYYY-MM-DD' Gregorian ISO."""
    return datetime.now(IRAN_TZ).date().isoformat()


def add_days_jalali(jdate_str: str, delta_days: int) -> str:
    """Add `delta_days` (positive or negative) to a Jalali date string."""
    jy, jm, jd = parse_jalali(jdate_str)
    gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
    new_g = date(gy, gm, gd) + timedelta(days=delta_days)
    njy, njm, njd = gregorian_to_jalali(new_g.year, new_g.month, new_g.day)
    return format_jalali(njy, njm, njd)


def next_jalali_occurrence(
    cadence: str,
    day_of_month: int | None = None,
    from_jdate: str | None = None,
) -> str:
    """Compute the next Jalali occurrence ('YYYY/MM/DD') for daily, weekly, or monthly_jalali."""
    base_str = from_jdate or today_jalali()
    jy, jm, jd = parse_jalali(base_str)

    if cadence == "daily":
        return add_days_jalali(base_str, 1)

    if cadence == "weekly":
        return add_days_jalali(base_str, 7)

    if cadence == "monthly_jalali":
        target_day = max(1, min(31, day_of_month or jd))
        # If target_day in current month is still strictly ahead, use current month
        cur_max = jalali_month_days(jy, jm)
        clamped_cur = min(target_day, cur_max)
        if clamped_cur > jd:
            return format_jalali(jy, jm, clamped_cur)
        # Otherwise advance to next Jalali month
        njm = jm + 1
        njy = jy
        if njm > 12:
            njm = 1
            njy += 1
        next_max = jalali_month_days(njy, njm)
        return format_jalali(njy, njm, min(target_day, next_max))

    raise ValueError(f"Unsupported cadence: {cadence!r}")
