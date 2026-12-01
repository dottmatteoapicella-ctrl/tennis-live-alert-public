"""Compare independently obtained normalized singles histories.
No provider is trusted merely because it returns ten rows.
"""
from tennis_t4 import timestamp,signal

def verify(primary, reference, now):
    def canonical(rows):
        if not isinstance(rows,list) or len(rows)<10:
            return None
        out=[]
        for r in rows:
            if not isinstance(r,dict):
                return None
            dt=timestamp(r.get("date"))
            opponent=r.get("opponent_key")
            won=r.get("won")
            if not dt or dt.date()>=now.date() or not isinstance(opponent,str) or not opponent or type(won) is not bool:
                return None
            out.append((dt.date().isoformat(),opponent,won))
        if len({r[0] for r in out})!=len(out):
            return None
        return sorted(out,reverse=True)[:10]
    a,b=canonical(primary),canonical(reference)
    return a is not None and a==b

def evaluate(primary_f, reference_f, primary_o, reference_o, odds, start, now):
    if not verify(primary_f,reference_f,now) or not verify(primary_o,reference_o,now):
        return False
    def results(rows):
        return [r["won"] for r in sorted(rows,key=lambda r:timestamp(r["date"]),reverse=True)[:10]]
    return signal(odds,results(primary_f),results(primary_o),start,now,True)
