"""Keep step status alongside the text returned by an MCP tool."""


class ToolReport(str):
    detail: str
    ok: bool

    def __new__(cls, text: str, *, detail: str | None = None, ok: bool = True) -> "ToolReport":
        report = super().__new__(cls, text)
        report.detail = text if detail is None else detail
        report.ok = ok
        return report

    def with_text(self, text: str) -> "ToolReport":
        return ToolReport(text, detail=self.detail, ok=self.ok)
