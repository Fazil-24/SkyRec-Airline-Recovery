"""Comms agent: after approval and fulfilment only. Gemini writes one template per (language, care type);
passenger-specific fields and the entitlement list are filled by code from data (never by the LLM)."""

from __future__ import annotations

import asyncio
import string

from langgraph.runtime import Runtime

from agents.state import RunContext, RunState, llm_fields, prompt
from core.llm import LLMUnavailable
from core.models import Entitlement, MessageTemplate, OutboundMessage, Plan
from core.scenario import to_gst

ALLOWED = {"first_name", "pnr", "old_flight", "new_flight", "new_dep", "destination", "cause", "extras", "decline_link"}
REQUIRED = {"pnr", "new_flight", "new_dep", "extras", "decline_link"}
LANG_NAMES = {"en": "English", "ar": "Arabic", "hi": "Hindi"}
CARE_TYPES = {
    "hotel": "Overnight wait: a hotel is provided.",
    "home": "Overnight wait for an Abu Dhabi resident: taxi home and back instead of a hotel.",
    "day": "Same-day rebooking: no hotel needed.",
}

# Reviewed, fixed translations for entitlement lines (FA-CARE-8.3: every entitlement is stated).
PHRASES: dict[str, dict[str, str]] = {
    "hotel": {
        "en": "Hotel: {hotel}, {nights} night(s), breakfast and dinner included.",
        "ar": "الفندق: {hotel}، عدد الليالي: {nights}، شاملة الإفطار والعشاء.",
        "hi": "होटल: {hotel}, {nights} रात, नाश्ता और रात का खाना शामिल।",
    },
    "meal": {
        "en": "Meal voucher: AED {amount}.",
        "ar": "قسيمة وجبات: {amount} درهم.",
        "hi": "भोजन वाउचर: AED {amount}।",
    },
    "FA-CARE-6.1": {
        "en": "Return transfers between the airport and your hotel.",
        "ar": "نقل ذهاباً وإياباً بين المطار والفندق.",
        "hi": "एयरपोर्ट और होटल के बीच आने-जाने की सुविधा।",
    },
    "FA-CARE-6.2": {
        "en": "Coach from AUH to DXB, leaving 4 hours before your flight.",
        "ar": "حافلة من مطار أبوظبي إلى مطار دبي تغادر قبل رحلتك بأربع ساعات.",
        "hi": "AUH से DXB तक कोच, आपकी उड़ान से 4 घंटे पहले रवाना।",
    },
    "FA-CARE-6.3": {
        "en": "Taxi home and back to the airport (up to AED 150 each way).",
        "ar": "سيارة أجرة إلى منزلك والعودة إلى المطار (حتى 150 درهماً لكل اتجاه).",
        "hi": "घर जाने और एयरपोर्ट वापस आने के लिए टैक्सी (हर तरफ़ AED 150 तक)।",
    },
    "lounge": {
        "en": "Lounge access while you wait at AUH.",
        "ar": "دخول الصالة أثناء الانتظار في مطار أبوظبي.",
        "hi": "AUH पर प्रतीक्षा के दौरान लाउंज की सुविधा।",
    },
    "assistance": {
        "en": "Assistance is booked on your new flight and your room is accessible.",
        "ar": "تم حجز المساعدة على رحلتك الجديدة، وغرفتك مجهزة لذوي الاحتياجات.",
        "hi": "आपकी नई उड़ान पर सहायता बुक है और आपका कमरा सुलभ है।",
    },
    "escort": {
        "en": "A Falcon Air escort is looking after the child; we will call the guardian within 60 minutes.",
        "ar": "يرافق موظف من طيران فالكون الطفل، وسنتصل بولي الأمر خلال 60 دقيقة.",
        "hi": "फाल्कन एयर का एस्कॉर्ट बच्चे की देखभाल कर रहा है; हम 60 मिनट के भीतर अभिभावक को कॉल करेंगे।",
    },
    "miles": {
        "en": "5,000 goodwill miles will be added to your account.",
        "ar": "ستتم إضافة 5,000 ميل تقديراً لك إلى حسابك.",
        "hi": "आपके खाते में 5,000 गुडविल मील जोड़े जाएंगे।",
    },
    "none": {
        "en": "No additional services are needed.",
        "ar": "لا توجد خدمات إضافية مطلوبة.",
        "hi": "किसी अतिरिक्त सेवा की आवश्यकता नहीं है।",
    },
}

FALLBACK: dict[str, MessageTemplate] = {
    "en": MessageTemplate(
        subject="Falcon Air: your new flight {new_flight}",
        body=(
            "Dear {first_name},\n\nWe are sorry. Your flight {old_flight} to {destination} could not operate due to "
            "{cause}. Your booking {pnr} is now on {new_flight}, departing {new_dep}.\n\nWhat we are providing:\n{extras}"
            "\n\nIf this does not suit you, choose another option or request a full refund: {decline_link}\n\nFalcon Air"
        ),
    ),
    "ar": MessageTemplate(
        subject="طيران فالكون: رحلتك الجديدة {new_flight}",
        body=(
            "عزيزي/عزيزتي {first_name}،\n\nنعتذر لك. لم تتمكن رحلتك {old_flight} إلى {destination} من الإقلاع بسبب "
            "{cause}. تم نقل حجزك {pnr} إلى الرحلة {new_flight}، المغادرة {new_dep}.\n\nما نقدمه لك:\n{extras}\n\n"
            "إذا لم يناسبك ذلك، يمكنك اختيار بديل آخر أو طلب استرداد كامل: {decline_link}\n\nطيران فالكون"
        ),
    ),
    "hi": MessageTemplate(
        subject="फाल्कन एयर: आपकी नई उड़ान {new_flight}",
        body=(
            "प्रिय {first_name},\n\nहमें खेद है। आपकी उड़ान {old_flight} ({destination}) {cause} के कारण संचालित नहीं हो सकी। "
            "आपकी बुकिंग {pnr} अब {new_flight} पर है, प्रस्थान {new_dep}।\n\nहम आपको यह प्रदान कर रहे हैं:\n{extras}\n\n"
            "यदि यह आपके लिए उपयुक्त नहीं है, तो दूसरा विकल्प चुनें या पूरा रिफ़ंड लें: {decline_link}\n\nफाल्कन एयर"
        ),
    ),
}


def care_type(plan: Plan) -> str:
    kinds = {e.clause if e.kind == "transport" else e.kind for e in plan.entitlements}
    return "hotel" if "hotel" in kinds else "home" if "FA-CARE-6.3" in kinds else "day"


def extras(ents: list[Entitlement], lang: str) -> str:
    lines = []
    for e in ents:
        key = e.clause if e.kind == "transport" else e.kind
        text = PHRASES[key][lang]
        if e.kind == "hotel":
            text = text.format(hotel=e.description.split(",")[0], nights=e.nights)
        elif e.kind == "meal":
            text = text.format(amount=e.amount_aed)
        lines.append(f"- {text}")
    return "\n".join(lines) or f"- {PHRASES['none'][lang]}"


def template_problems(t: MessageTemplate) -> list[str]:
    try:
        used = {f for part in (t.subject, t.body) for _, f, _, _ in string.Formatter().parse(part) if f}
    except ValueError as exc:
        return [f"malformed braces: {exc}"]
    return [f"unknown placeholder {{{f}}}" for f in used - ALLOWED] + [f"missing {{{f}}}" for f in REQUIRED - used]


async def comms(state: RunState, runtime: Runtime[RunContext]) -> RunState:
    ctx, event = runtime.context, state["event"]
    plans = {k: p for k, p in state["plans"].items() if p.status == "fulfilled"}  # FA-CARE-8.1: approved + secured
    cached = {tuple(k.split(":")): v for k, v in (state.get("templates") or {}).items()}
    segments = sorted({(p.language, care_type(p)) for p in plans.values()} - set(cached))

    async def template(lang: str, ctype: str) -> tuple[tuple[str, str], MessageTemplate, dict]:
        user = (
            f"Language: {LANG_NAMES[lang]}\nSituation: {CARE_TYPES[ctype]}\nCause: {event.cause}\n"
            f"Allowed placeholders: {sorted(ALLOWED)}\nRequired placeholders: {sorted(REQUIRED)}"
        )
        try:
            res = await ctx.llm.generate(system=prompt("comms"), prompt=user, schema=MessageTemplate, lite=True)
            if not template_problems(res.value):
                return (lang, ctype), res.value, llm_fields(res)
            why, spent = "; ".join(template_problems(res.value)), llm_fields(res)  # the call still cost money
        except LLMUnavailable as exc:
            why, spent = str(exc), {}
        return (
            (lang, ctype),
            FALLBACK[lang],
            {**spent, "decided_by": "rules", "rationale": f"Reviewed fallback template ({why})"},
        )

    templates = dict(cached)
    decisions = []
    for key, tpl, fields in await asyncio.gather(*(template(*s) for s in segments)):
        templates[key] = tpl
        decisions.append(
            ctx.ledger.new(
                "comms",
                f"template:{key[0]}:{key[1]}",
                f"Template for {LANG_NAMES[key[0]]} / {key[1]}",
                key=f"{len(state.get('history', []))}",
                inputs_summary=CARE_TYPES[key[1]],
                rationale=fields.pop("rationale", "Validated: only allowed placeholders, all required present."),
                policy_citations=["FA-CARE-8.2", "FA-CARE-8.3", "FA-CARE-8.4"],
                business_value="One reviewed template per segment: on-brand, in the passenger's language, at low cost.",
                **fields,
            )
        )

    messages, updated = {}, {}
    for k, p in plans.items():
        lead = state["pax"][k][0]
        a0 = p.assignments[0]
        fields = {
            "first_name": lead.first_name,
            "pnr": k,
            "old_flight": p.original_flight.split("/")[0],
            "new_flight": " + ".join(a.flight_no.split("/")[0] for a in p.assignments),
            "new_dep": f"{to_gst(p.new_dep):%d %b %H:%M} GST from {a0.origin}",
            "destination": p.destination,
            "cause": event.cause.lower(),
            "extras": extras(p.entitlements, p.language),
            "decline_link": f"https://falconair.example/manage/{k}",
        }
        tpl = templates[(p.language, care_type(p))]
        messages[k] = OutboundMessage(
            pnr=k,
            language=p.language,
            segment=care_type(p),
            subject=tpl.subject.format(**fields),
            body=tpl.body.format(**fields),
        )
        updated[k] = p.model_copy(update={"status": "notified"})
    decisions += [
        ctx.ledger.new(
            "comms",
            k,
            f"Message sent ({m.language}, {m.segment})",
            key=f"v{plans[k].version}",
            policy_citations=["FA-CARE-8.1", "FA-CARE-8.2"],
            business_value="Passenger knows the plan within the hour, in their own language.",
        )
        for k, m in messages.items()
    ]
    ctx.ledger.record(*decisions)
    return {
        "messages": messages,
        "plans": updated,
        "templates": {f"{a}:{b}": t for (a, b), t in templates.items()},
        "last_step": "comms",
        "history": ["comms"],
    }
