import csv
import threading
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

# ---------------------------------------------------------------------------
# Constants                                                          (#17)
# ---------------------------------------------------------------------------

COLUMNS = ["id", "date", "amount", "category", "description"]
CSV_PATH = Path(__file__).parent / "expenses.csv"

# Single-process lock prevents concurrent-save ID collisions         (#1)
_csv_lock = threading.Lock()

PRESET_CATEGORIES = [
    "Food",
    "Transport",
    "Housing",
    "Entertainment",
    "Health",
    "Shopping",
    "Education",
    "Other",
]

# ---------------------------------------------------------------------------
# Data layer — no st.* calls; raises OSError on I/O failure          (#3)
# ---------------------------------------------------------------------------

def initialize_csv() -> None:
    if not CSV_PATH.exists():
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=COLUMNS).writeheader()


def load_expenses() -> tuple[pd.DataFrame, int]:
    """Return (df, skipped_count). Raises OSError if the file can't be read."""
    initialize_csv()
    df = pd.read_csv(CSV_PATH, dtype=str)           # OSError propagates to caller

    if df.empty:
        return pd.DataFrame(columns=COLUMNS), 0

    # Coerce bad values to NaN so we can identify corrupted rows     (#12)
    df["id"] = pd.to_numeric(df["id"], errors="coerce")
    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    bad = df["id"].isna() | df["amount"].isna()
    skipped = int(bad.sum())
    df = df[~bad].reset_index(drop=True)
    df["id"] = df["id"].astype(int)
    df["amount"] = df["amount"].astype(float)
    return df, skipped


def next_id(df: pd.DataFrame) -> int:
    return 1 if df.empty else int(df["id"].max()) + 1


def save_expense(amount: float, category: str, description: str, date_str: str) -> None:
    """Append one row. Raises OSError on write failure."""
    with _csv_lock:                                                    # (#1)
        initialize_csv()
        df, _ = load_expenses()
        record = {
            "id": next_id(df),
            "date": date_str,
            "amount": round(amount, 2),
            "category": category,
            "description": description.strip()[:80],  # backstop; UI enforces max_chars=80
        }
        with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
            csv.DictWriter(f, fieldnames=COLUMNS).writerow(record)


def delete_expense(expense_id: int) -> bool:
    """
    Remove the row with the given id. Returns True if found and deleted.
    Raises OSError on write failure. Uses atomic tmp-then-replace.    (#2)
    """
    with _csv_lock:                                                    # (#1)
        df, _ = load_expenses()
        if expense_id not in df["id"].values:
            return False
        df = df[df["id"] != expense_id]
        tmp = CSV_PATH.with_suffix(".tmp")
        df.to_csv(tmp, index=False)
        tmp.replace(CSV_PATH)                                          # atomic on Windows NTFS
        return True


# ---------------------------------------------------------------------------
# UI helpers
# ---------------------------------------------------------------------------

def get_month_options(df: pd.DataFrame) -> list[str]:
    if df.empty:
        return ["All"]
    months = sorted(df["date"].str[:7].dropna().unique().tolist())
    return ["All"] + months


# ---------------------------------------------------------------------------
# Tab renderers
# ---------------------------------------------------------------------------

def render_add_form() -> None:
    st.subheader("Add a New Expense")

    # clear_on_submit=True removed: it wiped custom_category before     (#4)
    # the submit handler could read it. st.rerun() handles form reset.
    with st.form("add_expense"):
        amount = st.number_input(
            "Amount ($)",
            min_value=0.01,
            value=None,                                                # start empty (#9)
            step=0.01,
            format="%.2f",
            placeholder="0.00",
        )

        category_choice = st.selectbox("Category", PRESET_CATEGORIES)
        custom_category = ""
        if category_choice == "Other":
            custom_category = st.text_input("Specify category")

        description = st.text_input("Description", max_chars=80)
        expense_date = st.date_input("Date", value=date.today())

        submitted = st.form_submit_button("Add Expense", type="primary")

    if submitted:
        # Resolve category; apply title-case only to free-text input   (#13)
        if category_choice == "Other":
            category = custom_category.strip().title()
        else:
            category = category_choice

        if not category:
            st.error("Please specify a category.")
            return
        if amount is None:
            st.error("Please enter an amount.")
            return
        if not description.strip():
            st.error("Description cannot be empty.")
            return
        if expense_date > date.today():                                # (#10)
            st.warning("The date is in the future — saved anyway. Double-check if intentional.")

        try:
            save_expense(amount, category, description, expense_date.isoformat())
        except OSError as e:                                           # (#3)
            st.error(f"Could not save expense: {e}")
            return

        st.toast(f"Expense added: ${amount:.2f} — {category} — {description}")  # (#7)
        st.rerun()


def render_expenses_table(df: pd.DataFrame) -> None:
    if df.empty:
        st.info("No expenses to display.")
        return

    display = df.copy()
    display["amount"] = display["amount"].map("${:.2f}".format)
    st.dataframe(display, use_container_width=True, hide_index=True)

    total = df["amount"].sum()
    st.markdown(f"**Showing {len(df)} expense(s) &nbsp;|&nbsp; Total: ${total:.2f}**")


def render_delete_section(full_df: pd.DataFrame) -> None:
    """Delete widget. Always operates on the full dataset, not the filtered view. (#6)"""
    st.subheader("Delete an Expense")

    if full_df.empty:
        st.info("No expenses to delete.")
        return

    # Selectbox of real IDs is clearer than a free-form number input  (#11)
    valid_ids = sorted(full_df["id"].tolist())
    del_id = st.selectbox("Select expense ID", valid_ids, key="del_id")

    # Show the matching row so the user knows exactly what they're deleting
    row = full_df[full_df["id"] == del_id]
    if not row.empty:
        r = row.iloc[0]
        st.caption(
            f"#{int(r['id'])} | {r['date']} | ${float(r['amount']):.2f}"
            f" | {r['category']} | {r['description']}"
        )

    confirmed = st.checkbox("I want to permanently delete this expense", key="del_confirm")
    if st.button("Delete", disabled=not confirmed, type="primary", key="del_btn"):
        try:
            found = delete_expense(int(del_id))
        except OSError as e:                                           # (#3)
            st.error(f"Could not delete expense: {e}")
            return
        if found:
            st.toast(f"Deleted expense #{del_id}.")                   # (#7)
        else:
            st.error(f"No expense with ID {del_id} found.")
        st.session_state["del_confirm"] = False                       # (#5) reset checkbox
        st.rerun()


def render_category_chart(df: pd.DataFrame) -> None:
    if df.empty:                                                       # (#15 guard)
        st.info("No expenses to display.")
        return

    st.subheader("Spending by Category")
    by_category = df.groupby("category")["amount"].sum().sort_values(ascending=False)
    st.bar_chart(by_category)

    summary = by_category.reset_index()
    summary.columns = ["Category", "Total"]
    summary["Total"] = summary["Total"].map("${:.2f}".format)
    st.dataframe(summary, use_container_width=True, hide_index=True)
    st.markdown(f"**Grand total: ${df['amount'].sum():.2f}**")

    st.divider()
    st.subheader("Monthly Spending Trend")
    by_month = (
        df.assign(month=df["date"].str[:7])
        .groupby("month")["amount"]
        .sum()
        .sort_index()
    )
    by_month.index.name = "Month"
    st.line_chart(by_month)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(page_title="Expense Tracker", page_icon="💰", layout="centered")
    st.title("Personal Expense Tracker")

    # Surface file errors before rendering tabs                        (#15)
    try:
        df, skipped = load_expenses()
    except OSError as e:
        st.error(f"Could not read expenses.csv: {e}")
        st.stop()
        return

    if skipped:
        st.warning(f"Skipped {skipped} corrupted row(s) in expenses.csv.")

    tab1, tab2, tab3 = st.tabs(["Add Expense", "View Expenses", "Spending by Category"])

    with tab1:
        render_add_form()

    with tab2:
        st.subheader("View Expenses")
        month_options = get_month_options(df)

        # Preserve selected month across reruns. We manage the value   (#8)
        # manually because Streamlit may reset a keyed selectbox when
        # the options list length changes (e.g. after adding a new month).
        prev = st.session_state.get("month_filter_value", "All")
        default_idx = month_options.index(prev) if prev in month_options else 0
        selected_month = st.selectbox("Filter by month:", month_options, index=default_idx)
        st.session_state["month_filter_value"] = selected_month

        if selected_month == "All":
            filtered_df = df
            if not df.empty:
                st.markdown("**All Expenses**")
        else:
            filtered_df = df[df["date"].str.startswith(selected_month)].reset_index(drop=True)
            if filtered_df.empty:
                st.info(f"No expenses found for {selected_month}.")  # (#16) single message
            else:
                st.markdown(f"**Expenses for {selected_month}**")

        render_expenses_table(filtered_df)
        st.divider()
        render_delete_section(df)                                      # (#6) always full df

    with tab3:
        render_category_chart(df)


if __name__ == "__main__":
    main()
