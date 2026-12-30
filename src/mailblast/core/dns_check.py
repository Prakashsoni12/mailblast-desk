"""DNS deliverability checker (MX, SPF, DMARC) for sender domains using dnspython."""

from __future__ import annotations

from dataclasses import dataclass, field

import dns.resolver


@dataclass
class DomainDeliverabilityReport:
    domain: str
    has_mx: bool = False
    mx_records: list[str] = field(default_factory=list)
    has_spf: bool = False
    spf_record: str = ""
    has_dmarc: bool = False
    dmarc_record: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def summary_text(self) -> str:
        lines = [
            f"Domain: {self.domain}",
            f"MX: {'OK (' + ', '.join(self.mx_records[:2]) + ')' if self.has_mx else 'MISSING'}",
            f"SPF: {'OK — ' + self.spf_record if self.has_spf else 'MISSING'}",
            f"DMARC: {'OK — ' + self.dmarc_record if self.has_dmarc else 'MISSING'}",
        ]
        if self.warnings:
            lines.append("Warnings:")
            for w in self.warnings:
                lines.append(f"  - {w}")
        return "\n".join(lines)


def _query_txt(name: str, timeout: float = 4.0) -> list[str]:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = timeout
    try:
        answers = resolver.resolve(name, "TXT")
        results: list[str] = []
        for rdata in answers:
            txt = "".join(
                s.decode("utf-8", errors="replace") if isinstance(s, bytes) else str(s)
                for s in rdata.strings
            )
            results.append(txt)
        return results
    except Exception:
        return []


def check_domain_deliverability(email_or_domain: str, timeout: float = 4.0) -> DomainDeliverabilityReport:
    """Check MX, SPF, and DMARC records for a sender domain."""
    domain = email_or_domain.split("@")[-1].strip().lower()
    report = DomainDeliverabilityReport(domain=domain)
    if not domain or "." not in domain:
        report.warnings.append("Invalid sender domain.")
        return report

    # MX check
    resolver = dns.resolver.Resolver()
    resolver.lifetime = timeout
    try:
        mx_ans = resolver.resolve(domain, "MX")
        report.mx_records = sorted(str(r.exchange).rstrip(".") for r in mx_ans)
        report.has_mx = len(report.mx_records) > 0
    except Exception:
        report.has_mx = False

    if not report.has_mx:
        report.warnings.append(
            f"No MX record found for {domain}. Receiving servers (including Gmail) may reject mail."
        )

    # SPF check
    for txt in _query_txt(domain, timeout=timeout):
        if txt.lower().startswith("v=spf1"):
            report.has_spf = True
            report.spf_record = txt
            break
    if not report.has_spf:
        report.warnings.append(
            f"No SPF record (v=spf1) found on {domain}. Gmail frequently rejects or spams bulk mail without SPF."
        )

    # DMARC check
    for txt in _query_txt(f"_dmarc.{domain}", timeout=timeout):
        if txt.lower().startswith("v=dmarc1"):
            report.has_dmarc = True
            report.dmarc_record = txt
            break
    if not report.has_dmarc:
        report.warnings.append(
            f"No DMARC record (_dmarc.{domain}) found. Gmail requires DMARC + SPF/DKIM alignment for bulk senders."
        )

    return report
