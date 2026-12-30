"""Optional account-level financing stress for Kantu. No broker access."""
from datetime import date
from collections import Counter

import hybrid_study as study

MULTIPLES = (1.,1.25,1.5,2.)
RATE = .08
MARGIN = .75


def balances(cash,lots,rows,at):
    """Mark at the open, a batch reservation estimate, or the completed close.

    Unused proceeds of a partial sale remain reserved in v47, but reduce the loan.
    The open plus new entries is a planning snapshot, not an intraday price path.
    """
    equity,gross = cash,0.
    for lot in lots:
        row,p = rows[lot.symbol],lot.p
        price = row.close if at=="close" else row.opening
        if at=="entry" and row.day==lot.initial.day:
            price = p.entry
        factor = row.adj/lot.initial.adj
        equity += lot.money*(1+p.mark(price,factor,study.FEE[lot.symbol]))
        gross += lot.money*p.left*price*factor/p.entry
    return equity,gross


class Financing:
    """Amounts are measured in units of the initial account, interest in calendar days."""
    def __init__(self,multiple,rate=RATE,margin=MARGIN,cap=False,full=False):
        if not (1<=multiple<=3 and 0<=rate<=1 and 0<margin<=1):
            raise ValueError("Invalid financing scenario")
        self.multiple,self.rate,self.margin,self.cap = multiple,rate,margin,cap
        self.full = full
        self.last,self.debt = None,0.
        self.fees,self.max_debt,self.peak = 0.,0.,0.
        self.breaches,self.borrowed = {},set()
        self.shortfall = 0.
        self.depleted = None
        self.observations = Counter()

    def accrue(self,day):
        here = date.fromisoformat(day)
        elapsed = (here-self.last).days if self.last else 0
        if elapsed<0:
            raise ValueError("Unordered calendar")
        self.last = here
        cost = self.debt*self.rate*elapsed/360
        self.fees += cost
        return cost

    def capacity(self,prior,cash,lots,rows):
        if self.multiple==1.:
            return max(0.,cash)
        equity,gross = balances(cash,lots,rows,"open")
        # Keep the original budgets reserved. Do not compound an opening windfall.
        base = max(0.,equity if self.full else min(prior,equity))
        remaining = min(cash+(self.multiple-1)*base,self.multiple*base-gross)
        if self.cap:
            # Include at least the largest modelled one-way fee on the new order.
            room = (equity-self.margin*gross)/(self.margin+max(study.FEE.values())/2)
            remaining = min(remaining,room)
        return max(0.,remaining)

    def inspect(self,day,cash,lots,rows,at):
        equity,gross = balances(cash,lots,rows,at)
        if equity<=0 and not self.depleted:
            self.depleted = day
        if equity>0:
            self.peak = max(self.peak,gross/equity)
        need = self.margin*gross-equity
        if need>1e-9:
            self.breaches.setdefault(day,at)
            self.observations[at]+=1
            self.shortfall = max(self.shortfall,need)
        if at=="close":
            # Cash allocated to a round trip is fee-inclusive; no interest on cash-only entries.
            self.debt = max(0.,min(-cash,gross-equity)) if self.multiple>1 else 0.
            if self.debt>1e-9:
                self.borrowed.add(day)
            self.max_debt = max(self.max_debt,self.debt)

    def diagnostics(self):
        return dict(interest=study.pct(self.fees),peak=round(self.peak,4),maxDebt=study.pct(self.max_debt),
                    loanNights=len(self.borrowed),breachDays=len(self.breaches),
                    first=next(iter(self.breaches),None),gap=study.pct(self.shortfall),
                    stages=dict(self.observations),depleted=self.depleted)


def simulate(days,books,rule,multiple,rate=RATE,margin=MARGIN,cap=False,full=False):
    ledger = Financing(multiple,rate,margin,cap,full)
    curve,closed,pending = study.account(days,books,rule,financing=ledger)
    out = ledger.diagnostics()
    if ledger.depleted:
        return dict(out,days=len(curve))
    result = study.stats(curve)
    result.pop("months")
    return dict(out,**result,closed=len(closed),pending=pending)


def report():
    calendar,books,_,_ = study.load()
    report = dict(rate=RATE,margin=MARGIN,windows={})
    for name,(first,last) in study.WINDOWS.items():
        end = calendar[-1] if name=="recent" else last
        days = [d for d in calendar if first<=d<=end]
        subset = dict(SOXL=books["SOXL"]) if name=="cycle" else books
        if not days or any(set(days)-set(group) for group in subset.values()):
            raise ValueError("Incomplete financing calendar")
        window = report["windows"][name] = dict(first=days[0],last=days[-1],days=len(days),runs={})
        for rule in ("base","trim","structure","mix"):
            variants = {}
            for style,full in (("scaled",False),("full",True)):
                variants[style] = {}
                for model,kwargs in (("stress",{}),("capped",dict(cap=True)),("high",dict(rate=.12))):
                    variants[style][model] = {str(m):simulate(days,subset,rule,m,full=full,**kwargs)
                                              for m in MULTIPLES}
            window["runs"][rule] = variants
    return report
