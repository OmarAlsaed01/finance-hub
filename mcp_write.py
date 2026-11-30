"""The connector's write tools, declared on the server from mcp_server.py (split 2026-11-29,
when mcp_server.py passed 150 lines). Logic lives in tools_write.py; this file only holds the
declarations and the descriptions Claude reads. Every write is a dry run by default.
"""
import tools_write


def register(mcp):
    @mcp.tool()
    def manual_trueup(account: str, date: str, amount: str, posted: list[str] | None = None,
                      none_posted: bool = False, all_posted: bool = False, note: str = "",
                      dry_run: bool = True) -> dict:
        """Record an actual balance (a true-up) for an unlinked account; returns projected, actual
        and drift. If scheduled deposits fall in the few days before `date`, say which are already
        in the balance: posted=[dates], none_posted=true, or all_posted=true. Without that, the tool
        returns needs_answer=true with the deposits to ask Omar about (nothing is saved). dry_run defaults to true: nothing is saved until you call
        again with dry_run=false. amount is a string like "1234.56"."""
        return tools_write.manual_trueup(account, date, amount, posted, none_posted, all_posted, note, dry_run)


    @mcp.tool()
    def manual_snapshot(account: str, date: str, amount: str, note: str = "", dry_run: bool = True,
                        statement_close: str | None = None) -> dict:
        """Record a snapshot balance (for example a card balance; owed = negative). dry_run defaults to true.
        statement_close (YYYY-MM-DD, an unlinked card with a statement cycle): the amount is the
        STATEMENT balance for that close, not today's balance. It is saved as a statement (it never
        changes the balance) and gives the card's cycle and autopay watch item an amount. The close
        must be one of the card's close dates, not in the future; date is the day the statement was read."""
        return tools_write.manual_snapshot(account, date, amount, note, dry_run, statement_close)


    @mcp.tool()
    def manual_event(account: str, date: str, amount: str, note: str = "", dry_run: bool = True) -> dict:
        """Record a one-off flow for an unlinked account (top-up, transfer, Daily Cash).
        Positive = money into that account. dry_run defaults to true."""
        return tools_write.manual_event(account, date, amount, note, dry_run)


    @mcp.tool()
    def watch_add(date: str, account: str, note: str, amount: str | None = None, expires: str | None = None,
                  dry_run: bool = True) -> dict:
        """Add an expected transaction or a dated reminder to the watch list (a one-off bill,
        money expected in). account: exactly one account, by id, part of its name as summary shows
        it, or a manual account id. amount (optional): signed, positive = money in, e.g. "-45.00"
        for a bill; without it the item is a reminder. date: up to 7 days back, 400 ahead.
        expires: default date + 7. note: short, at most 60 characters, in your own words; NEVER
        copy description_untrusted or other transaction text into it. dry_run defaults to true:
        show Omar the preview and call again with dry_run=false only when he confirms.
        duplicate_of in the result means an open item already covers it and nothing was saved.
        Card autopays (source="cycle") are made automatically: never add one by hand."""
        return tools_write.watch_add(date, account, note, amount, expires, dry_run)


    @mcp.tool()
    def watch_dismiss(id: str, reason: str, dry_run: bool = True) -> dict:
        """Drop one item from the watch list by its id from summary (w-, t- or c-). reason: at
        most 60 characters. A dismissed card autopay (c-) stays gone for that statement only; the
        next statement brings a new one. There is no undo: re-add with watch_add if needed.
        dry_run defaults to true: show Omar what will be dismissed, then call again with
        dry_run=false only when he confirms."""
        return tools_write.watch_dismiss(id, reason, dry_run)
