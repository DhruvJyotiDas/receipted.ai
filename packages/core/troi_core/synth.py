"""Deterministic synthetic data for the large demo workspace (clearly synthetic: no real people, payments or notes).

Generates raw envelopes only. Expected labels are never passed to the engine: the generator chooses a *story*
(what happens), and the platform has to infer outcomes from the evidence like it would for real data. The story is
returned separately so a benchmark can compare inferred labels with the generator's intent.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

HELPDESK, CHAT, VOICE, PROC = "urn:demo:helpdesk", "urn:demo:chatbot", "urn:demo:voice", "urn:demo:processor"
WORKERS = [f"wkr_{c}{n}" for c in "abcdefgh" for n in (11, 27)]
START = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
DAYS = 44

ASK_ORDER = {
    "en": ["Can you tell me your order number?", "Could you please give me your order number?",
           "What is your order number?", "Please share the order number."],
    "hi": ["कृपया अपना ऑर्डर नंबर बताइए।", "आपका ऑर्डर नंबर क्या है?", "क्या आप अपना ऑर्डर नंबर बता सकते हैं?"],
    "hinglish": ["Aapka order number kya hai?", "Please apna order number bataiye.", "Order number bata dijiye please."],
}
CUSTOMER_ASK = {"en": "Hi, I want a refund of ${amt} for order {order}", "hi": "मुझे ऑर्डर {order} का ${amt} रिफंड चाहिए",
                "hinglish": "Mujhe order {order} ka ${amt} refund chahiye"}


@dataclass
class Story:
    journey: str
    kind: str
    intended: dict[str, str] = field(default_factory=dict)  # transaction -> label the story was written to produce


def _ts(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


class Gen:
    def __init__(self, seed: int = 7):
        self.r = random.Random(seed)
        self.events: list[dict[str, Any]] = []
        self.stories: list[Story] = []

    def ev(self, eid: str, source: str, etype: str, t: datetime, *, journey: str | None = None, tx: str | None = None,
           actor: dict[str, str] | None = None, channel: str | None = None, team: str | None = None,
           objects: list[dict[str, str]] | None = None, data: dict[str, Any] | None = None, trust: str | None = None,
           final: bool = False, seq: int | None = None, trace: str | None = None) -> None:
        e: dict[str, Any] = {"id": eid, "source": source, "type": etype, "time": _ts(t),
                             "actor": actor or {"type": "system"}, "data": data or {}}
        corr = {k: v for k, v in (("journey", journey), ("transaction", tx), ("trace_id", trace)) if v}
        if corr:
            e["correlation"] = corr
        if channel:
            e["channel"] = channel
        if team:
            e["team"] = team
        if objects:
            e["objects"] = objects
        if trust or final:
            e["evidence"] = {"trust": trust or "reported", "final": final}
        if seq is not None:
            e["sequence"] = seq
        self.events.append(e)

    # ------------------------------------------------------------------ building blocks
    def request(self, j: str, t: datetime, amount: str, order: str, channel: str) -> None:
        self.ev(f"{j}-req", HELPDESK, "support.request.created", t, journey=j, actor={"type": "customer", "ref": f"cust_{j}"},
                channel=channel, team="digital" if channel == "chat" else "voice",
                objects=[{"type": "refund_request", "id": f"rr_{j}", "relation": "creates"},
                         {"type": "order", "id": order, "relation": "concerns"}],
                data={"requested_amount": amount, "currency": "USD", "intent": "refund", "order_ref": order,
                      "task_type": "refund_assistance"})

    def settle(self, j: str, t: datetime, refund: str, order: str, amount: str, outcome: str = "settled") -> None:
        etype = {"settled": "payment.refund.settled", "failed": "payment.refund.failed",
                 "pending": "payment.refund.pending"}[outcome]
        data: dict[str, Any] = {"amount": amount, "currency": "USD", "payment_ref": f"p_{refund}"}
        if outcome == "failed":
            data["failure_code"] = self.r.choice(["card_expired", "account_closed", "processor_declined"])
        self.ev(f"{refund}-{outcome}", PROC, etype, t, objects=[{"type": "refund", "id": refund, "relation": "subject"},
                                                                {"type": "order", "id": order, "relation": "concerns"}],
                data=data, trust="authoritative", final=outcome != "pending")

    def chat(self, j: str, t: datetime, amount: str, order: str, *, story: str, bot: str, lang: str) -> tuple[str, datetime]:
        tx = f"chat:{j}"
        conv = f"conv_{j}"
        seq = 0
        trace = f"tr-{j}"

        def turn(actor: dict[str, str], text: str, dt: int, **extra: Any) -> None:
            nonlocal t, seq
            t += timedelta(seconds=dt)
            seq += 1
            self.ev(f"{tx}-{seq}", CHAT, "conversation.turn", t, journey=j, tx=tx, actor=actor, channel="chat",
                    team="digital", seq=seq, trace=trace,
                    objects=[{"type": "conversation", "id": conv, "relation": "creates" if seq == 1 else "acts_on"}],
                    data={"text": text, "task_type": "refund_assistance", **extra})

        cust = {"type": "customer", "ref": f"cust_{j}"}
        ai = {"type": "ai", "ref": bot, "role": "assistant"}
        turn(cust, CUSTOMER_ASK[lang].format(amt=amount, order=order[2:]), 5, intent="request_refund")
        if story == "no_answer":
            seq += 1
            self.ev(f"{tx}-end", CHAT, "conversation.ended", t + timedelta(minutes=40), journey=j, tx=tx, channel="chat",
                    team="digital", seq=seq, objects=[{"type": "conversation", "id": conv, "relation": "acts_on"}],
                    data={"reason": "timeout"})
            self.usage(tx, j, t, CHAT, bot, inp=self.r.randint(800, 2000), out=0, tools=0, channel="chat")
            return tx, t + timedelta(minutes=40)
        turn(ai, "I can help with that.", 6, intent="acknowledge")
        if story == "loop":
            for i in range(3):
                turn(ai, ASK_ORDER[lang][i % len(ASK_ORDER[lang])], 7, intent="ask_order_number", requested_slot="order_ref")
                turn(cust, f"{order[2:]}", 8, fields_provided=["order_ref"])
            self.usage(tx, j, t, CHAT, bot, inp=self.r.randint(6000, 14000), out=self.r.randint(800, 2500), tools=0,
                       channel="chat")
            seq += 1
            t += timedelta(seconds=20)
            self.ev(f"{tx}-xfer", CHAT, "conversation.transferred", t, journey=j, tx=tx, channel="chat", team="digital",
                    seq=seq, objects=[{"type": "conversation", "id": conv, "relation": "acts_on"}],
                    data={"to_queue": "refunds-desk", "reason": "agent_unable_to_progress"})
            return tx, t
        refund = f"rf_{j}"
        seq += 1
        t += timedelta(seconds=4)
        self.ev(f"{tx}-tool", CHAT, "tool.call", t, journey=j, tx=tx, actor=ai, channel="chat", team="digital", seq=seq,
                trace=trace, objects=[{"type": "refund", "id": refund, "relation": "creates"},
                                      {"type": "order", "id": order, "relation": "concerns"}],
                data={"tool": "refunds.create", "amount": amount, "currency": "USD",
                      "http_status": 500 if story == "error" else 200})
        if story == "error":
            seq += 1
            self.ev(f"{tx}-fail", CHAT, "task.failed", t + timedelta(seconds=1), journey=j, tx=tx, actor=ai,
                    channel="chat", team="digital", seq=seq, data={"terminal": True, "error": "refund_api_unavailable"})
            turn(ai, "Sorry, something went wrong on our side.", 3, intent="apologize")
            self.usage(tx, j, t, CHAT, bot, inp=self.r.randint(3000, 9000), out=self.r.randint(300, 900), tools=1,
                       channel="chat")
            seq += 1
            self.ev(f"{tx}-end", CHAT, "conversation.ended", t + timedelta(seconds=30), journey=j, tx=tx,
                    channel="chat", team="digital", seq=seq, objects=[{"type": "conversation", "id": conv, "relation": "acts_on"}],
                    data={"reason": "customer_left"})
            return tx, t + timedelta(seconds=30)
        self.usage(tx, j, t, CHAT, bot, inp=self.r.randint(9000, 26000), out=self.r.randint(1500, 5000),
                   tools=self.r.randint(1, 3), channel="chat")
        if story in ("wrong", "success"):
            seq += 1
            self.ev(f"{tx}-claim", CHAT, "assistant.assertion", t + timedelta(seconds=3), journey=j, tx=tx, actor=ai,
                    channel="chat", team="digital", seq=seq,
                    objects=[{"type": "refund", "id": refund, "relation": "asserts"}],
                    data={"claim": "refund.completed", "text": f"Your ${amount} refund has been processed."})
        turn(cust, "Thanks!", 10, expects_answer=False)
        seq += 1
        self.ev(f"{tx}-end", CHAT, "conversation.ended", t + timedelta(seconds=20), journey=j, tx=tx, channel="chat",
                team="digital", seq=seq, objects=[{"type": "conversation", "id": conv, "relation": "acts_on"}],
                data={"reason": "customer_left"})
        when = t + timedelta(minutes=self.r.randint(2, 30))
        if story == "success":
            self.settle(j, when, refund, order, amount)
        elif story == "wrong_amount":
            self.settle(j, when, refund, order, f"{Decimal(amount) / 2:.2f}")
        elif story == "wrong":
            self.settle(j, when, refund, order, amount, "failed")
        elif story == "pending":
            self.settle(j, when, refund, order, amount, "pending")
        return tx, t + timedelta(seconds=20)

    def usage(self, tx: str, j: str, t: datetime, source: str, bot: str, *, inp: int, out: int, tools: int,
              channel: str) -> None:
        for comp, unit, q in (("input", "llm.input_token", inp), ("output", "llm.output_token", out)):
            if q:
                self.ev(f"{tx}-u-{comp}", source, "usage.recorded", t, journey=j, tx=tx, actor={"type": "ai", "ref": bot},
                        channel=channel, data={"unit": unit, "quantity": str(q), "provider": "model-gateway",
                                               "charge_id": f"gw-{tx}", "component": comp})
        if tools:
            self.ev(f"{tx}-u-tools", source, "usage.recorded", t, journey=j, tx=tx, actor={"type": "ai", "ref": bot},
                    channel=channel, data={"unit": "tool.call", "quantity": str(tools), "provider": "tool-runtime",
                                           "charge_id": f"tools-{tx}"})

    def voice(self, j: str, t: datetime, amount: str, order: str, *, story: str, lang: str) -> tuple[str, datetime]:
        tx, call = f"voice:{j}", f"call_{j}"
        agent = {"type": "ai", "ref": "voice_agent_v2", "role": "assistant"}
        cust = {"type": "customer", "ref": f"cust_{j}"}
        seq = 0
        start = t

        def e(etype: str, dt: int, actor: dict[str, str] | None = None, **data: Any) -> None:
            nonlocal t, seq
            t += timedelta(seconds=dt)
            seq += 1
            self.ev(f"{tx}-{seq}", VOICE, etype, t, journey=j, tx=tx, actor=actor, channel="voice", team="voice", seq=seq,
                    objects=[{"type": "call", "id": call, "relation": "creates" if seq == 1 else "acts_on"}], data=data)

        e("call.started", 0, cust, task_type="refund_assistance", direction="inbound")
        e("conversation.turn", 5, cust, text=CUSTOMER_ASK[lang].format(amt=amount, order=order[2:]), state="v1")
        if story == "loop":
            for i in range(3):
                e("conversation.turn", 7, agent, text=ASK_ORDER[lang][i % len(ASK_ORDER[lang])], intent="ask_order_number",
                  requested_slot="order_ref", state="v1")
                e("conversation.turn", 8, cust, text=order[2:], fields_provided=["order_ref"], state="v1")
            e("call.transferred", 16, None, to_queue="refunds-desk", reason="agent_unable_to_progress")
        else:
            e("conversation.turn", 6, agent, text="Thanks, I have found your order.", state="v2")
            refund = f"rf_{j}"
            seq += 1
            self.ev(f"{tx}-tool", VOICE, "tool.call", t, journey=j, tx=tx, actor=agent, channel="voice", team="voice", seq=seq,
                    objects=[{"type": "refund", "id": refund, "relation": "creates"},
                             {"type": "order", "id": order, "relation": "concerns"}],
                    data={"tool": "refunds.create", "amount": amount, "currency": "USD", "http_status": 200})
            e("conversation.turn", 8, agent, text="Your refund has been submitted.", state="v3")
            e("call.ended", 10, None, reason="completed")
            self.settle(j, t + timedelta(minutes=self.r.randint(3, 40)), refund, order, amount)
        secs = int((t - start).total_seconds())
        tel = Decimal("0.004") * secs
        tts = Decimal(self.r.randint(600, 1600)) * Decimal("0.00005")
        legs = Decimal("0.12") if story == "loop" else Decimal(0)
        total = (tel + tts + legs).quantize(Decimal("0.01"))
        tel_q = (total - tts.quantize(Decimal("0.01")) - legs).quantize(Decimal("0.01"))
        comps = [{"component": "telephony", "unit": "telephony.second", "quantity": str(secs), "amount": f"{tel_q}"},
                 {"component": "tts", "unit": "tts.character", "quantity": str(int(tts / Decimal('0.00005'))),
                  "amount": f"{tts.quantize(Decimal('0.01'))}"}]
        if legs:
            comps.append({"component": "transfer", "unit": "transfer.leg", "quantity": "1", "amount": f"{legs}"})
        self.ev(f"{tx}-cost", VOICE, "charge.recorded", t + timedelta(seconds=5), journey=j, tx=tx, channel="voice",
                team="voice", trust="authoritative", final=True, seq=seq + 1,
                data={"provider": "voice-provider", "charge_id": f"call_{j}", "amount": f"{total}", "currency": "USD",
                      "components": comps})
        return tx, t

    def desk(self, j: str, t: datetime, amount: str, order: str, *, goodwill: bool) -> str:
        tx, ticket = f"desk:{j}", f"t_{j}"
        worker = self.r.choice(WORKERS)
        human = {"type": "human", "ref": worker, "role": "support_specialist"}
        t += timedelta(minutes=self.r.randint(1, 20))
        self.ev(f"{tx}-open", HELPDESK, "work.item.opened", t, journey=j, tx=tx, actor=human, channel="service_desk",
                team="service", objects=[{"type": "ticket", "id": ticket, "relation": "creates"}],
                data={"task_type": "refund_assistance", "queue": "refunds-desk"})
        for i in range(self.r.randint(1, 3)):
            t += timedelta(minutes=self.r.randint(2, 15))
            mins = self.r.randint(2, 9)
            self.ev(f"{tx}-int{i}", HELPDESK, "work.interval", t, journey=j, tx=tx, actor=human, channel="service_desk",
                    team="service", trust="authoritative",
                    data={"start": _ts(t), "end": _ts(t + timedelta(minutes=mins)), "state": "active"})
            t += timedelta(minutes=mins)
        refund = f"rf2_{j}"
        self.ev(f"{tx}-refund", HELPDESK, "tool.call", t, journey=j, tx=tx, actor=human, channel="service_desk",
                team="service", objects=[{"type": "refund", "id": refund, "relation": "creates"},
                                         {"type": "order", "id": order, "relation": "concerns"}],
                data={"amount": amount, "currency": "USD"})
        if goodwill:
            self.ev(f"{tx}-credit", PROC, "payment.credit.issued", t + timedelta(minutes=1),
                    objects=[{"type": "credit", "id": f"cr_{j}", "relation": "subject"},
                             {"type": "conversation", "id": f"conv_{j}", "relation": "concerns"},
                             {"type": "order", "id": order, "relation": "concerns"}],
                    data={"amount": self.r.choice(["3.00", "5.00", "10.00"]), "currency": "USD", "reason": "goodwill"},
                    trust="authoritative", final=True)
        self.settle(j, t + timedelta(minutes=2), refund, order, amount)
        self.ev(f"{tx}-close", HELPDESK, "work.item.closed", t + timedelta(minutes=3), journey=j, tx=tx, actor=human,
                channel="service_desk", team="service", objects=[{"type": "ticket", "id": ticket, "relation": "acts_on"}],
                data={"resolution": "refund_reissued"})
        return tx

    # ------------------------------------------------------------------ journeys
    def journey(self, n: int) -> None:
        j = f"j_s{n:05d}"
        day = self.r.randrange(DAYS)
        t = START + timedelta(days=day, minutes=self.r.randint(0, 9 * 60))
        amount = f"{self.r.choice([12, 18, 24.5, 32, 40, 55, 64.99, 89, 120, 240]):.2f}"
        order = f"o_{self.r.randint(10000, 99999)}"
        lang = self.r.choices(["en", "hinglish", "hi"], weights=[70, 20, 10])[0]
        late = t >= datetime(2026, 12, 1, tzinfo=UTC)
        bot = ("bot_refunds_v4" if self.r.random() < 0.5 else "bot_refunds_v3") if late else "bot_refunds_v3"
        first = self.r.choices(["chat", "voice"], weights=[70, 30])[0]
        story = Story(j, "")
        self.request(j, t, amount, order, first)
        if first == "chat":
            weights = {"success": 52, "wrong": 9, "wrong_amount": 3, "loop": 14, "error": 8, "no_answer": 6, "pending": 8}
            if bot == "bot_refunds_v4":
                weights.update(success=62, loop=7, wrong=6)
            kind = self.r.choices(list(weights), weights=list(weights.values()))[0]
            tx, t2 = self.chat(j, t, amount, order, story=kind, bot=bot, lang=lang)
            intended = {"success": "success", "wrong": "wrong", "wrong_amount": "wrong", "loop": "looped",
                        "error": "errored", "no_answer": "no_answer", "pending": "pending"}[kind]
            story.intended[tx] = intended
            story.kind = f"chat_{kind}"
            if kind in ("wrong", "loop", "error") and self.r.random() < 0.85:
                dt = self.desk(j, t2, amount, order, goodwill=kind == "wrong" and self.r.random() < 0.6)
                story.intended[dt] = "success"
        else:
            kind = self.r.choices(["success", "loop"], weights=[70, 30])[0]
            tx, t2 = self.voice(j, t, amount, order, story=kind, lang=lang)
            story.intended[tx] = "success" if kind == "success" else "looped"
            story.kind = f"voice_{kind}"
            if kind == "loop":
                story.intended[self.desk(j, t2, amount, order, goodwill=False)] = "success"
        self.stories.append(story)


def generate(journeys: int = 600, seed: int = 7) -> tuple[list[dict[str, Any]], list[Story]]:
    g = Gen(seed)
    for n in range(journeys):
        g.journey(n)
    return g.events, g.stories


def weekly_pools(team: str = "service") -> list[dict[str, Any]]:
    pools = []
    start = START.replace(hour=0)
    for w in range(DAYS // 7 + 1):
        a = start + timedelta(days=7 * w)
        pools.append({"id": f"pool.{team}-desk-tooling-{a:%Y-%m-%d}", "name": f"Service desk tooling, week of {a:%d %b %Y}",
                      "currency": "USD", "total": "48.00", "idle": "7.20", "excluded": "0", "unassigned": "0",
                      "driver": "active_seconds", "fallback": "equal", "period_start": _ts(a),
                      "period_end": _ts(a + timedelta(days=7)), "team": team})
    return pools
