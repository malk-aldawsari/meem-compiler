"""Rules and records, from a fixed seed:  gen.py <records> <rules file> <data file> [seed]"""
import random, sys

RULES = """
rule "gold" when tier == "gold" and total >= 100000 then discount = total * 10 / 100 note = "gold"
rule "silver" when tier == "silver" and total >= 100000 then discount = total * 5 / 100 note = "silver"
rule "small" when total < 5000 and not (tier == "gold" or tier == "silver") then shipping = 2500
rule "free" when total >= 5000 or tier == "gold" then shipping = 0
rule "heavy" when weight > 20000 and country != "SA" then shipping = shipping + (weight - 20000) / 1000 * 150
rule "far" when country == "NZ" or country == "AR" or country == "CL" then shipping = shipping * 2 + 1000
rule "new" when new and total - discount > 500000 then hold = true note = note + "; call"
rule "many" when items % 12 == 0 and items > 0 then discount = discount + items * 100
rule "cap" when discount > total / 4 then discount = total / 4 note = note + "; capped"
rule "age" when -age + 90 < 30 then note = note + "; senior" discount = discount + 500
"""


def main(count, rules, data, seed=1):
    r = random.Random(seed)
    with open(rules, "w") as f:
        f.write(RULES)
    with open(data, "w") as f:
        for _ in range(count):
            f.write(f'total = {r.randrange(1_000_000)}, tier = "{r.choice(["gold", "silver", "none", "none"])}", new = {r.choice(["true", "false"])}, '
                    f'items = {r.randrange(60)}, weight = {r.randrange(50_000)}, country = "{r.choice(["SA", "AE", "NZ", "CL", "EG"])}", '
                    f'age = {r.randrange(18, 95)}, discount = 0, shipping = 0, note = "", unused = -{r.randrange(9)}\n')


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], sys.argv[3], *map(int, sys.argv[4:]))
