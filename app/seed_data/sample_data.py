"""SAMPLE demo data. Fictional items written for the prototype demo because no live API keys or outbound news
access were available at build time. Every item is stored with is_sample = TRUE and labelled SAMPLE in the UI.
URLs point at sample.invalid. No quotes are attributed to real people.

verdicts: {account_slug: (verdict, sentiment, reason, topics)}; applied only if the Boolean search matches.
"""

R, U, X = "relevant", "uncertain", "irrelevant"


def v(verdict, sentiment, reason, *topics):
    return (verdict, sentiment, reason, list(topics))


ITEMS = [
    # ------------------------------------------------------------------ BMW news
    dict(key="bmw-ix3-launch", source="news", platform="web", outlet="paultan.org", hours_ago=5,
         title="BMW Group Malaysia launches locally assembled iX3 with RM15,000 launch rebate",
         body="BMW Group Malaysia today launched the new iX3 at its Kulim plant event. The locally assembled electric "
              "SAV comes with an eight-year battery warranty and a launch rebate for the first 500 customers.",
         verdicts={"bmw": v(R, "positive", "Local launch of the iX3 by BMW Group Malaysia.", "launch", "ev")}),
    dict(key="bmw-x5-phev", source="news", platform="web", outlet="Carlist", hours_ago=20,
         title="The BMW X5 xDrive50e arrives in Malaysia with a lower price than before",
         body="The plug-in hybrid BMW X5 xDrive50e is now on sale in Malaysia, priced lower thanks to local assembly.",
         verdicts={"bmw": v(R, "positive", "Malaysian pricing for the X5 plug-in hybrid.", "pricing", "phev")}),
    dict(key="bmw-recall", source="news", platform="web", outlet="The Star", hours_ago=30,
         title="Owners report delays in BMW recall repairs in Malaysia",
         body="Several owners say parts for a BMW airbag recall have taken weeks to arrive at Malaysian dealers. "
              "The company said affected customers will be contacted directly.",
         verdicts={"bmw": v(R, "negative", "Recall repair delays at Malaysian dealers.", "recall", "aftersales")}),
    dict(key="bmw-chinese", source="news", platform="web", outlet="Sin Chew", hours_ago=26, lang="zh",
         title="大马宝马集团推出全新电动车充电网络",
         body="大马宝马集团今天宣布在全国增设快速充电站，让电动车车主更方便。",
         verdicts={"bmw": v(R, "positive", "BMW Group Malaysia expands its EV charging network.", "ev", "charging")}),
    dict(key="mini-showroom", source="news", platform="web", outlet="Malay Mail", hours_ago=44,
         title="MINI Malaysia opens new flagship showroom in Penang",
         body="MINI Malaysia has opened a new flagship showroom in Penang with a dedicated electric vehicle lounge.",
         verdicts={"bmw": v(R, "positive", "New MINI Malaysia showroom.", "dealer", "mini")}),
    dict(key="motorrad-gs", source="news", platform="web", outlet="Bernama", hours_ago=52,
         title="BMW Motorrad Malaysia unveils the new R 1300 GS Adventure",
         body="BMW Motorrad Malaysia has introduced the R 1300 GS Adventure, with deliveries starting next month.",
         verdicts={"bmw": v(R, "positive", "Motorrad Malaysia model launch.", "motorrad", "launch")}),
    dict(key="bmw-m340i-1", source="news", platform="web", outlet="paultan.org", hours_ago=60,
         title="Driven: BMW M340i xDrive, still Malaysia's favourite sports sedan",
         body="We spent a week with the BMW M340i xDrive on Malaysian roads. Strong straight-six, sharp handling.",
         verdicts={"bmw": v(R, "positive", "Local review of the M340i.", "review")}),
    dict(key="bmw-m340i-2", source="news", platform="web", outlet="Carlist", hours_ago=70,
         title="BMW M340i Pro gets a price cut in Malaysia",
         body="The BMW M340i Pro is now cheaper in Malaysia following the updated CKD pricing.",
         verdicts={"bmw": v(R, "positive", "Malaysian price change for the M340i.", "pricing")}),
    dict(key="bmw-charging-malay", source="news", platform="web", outlet="Berita Harian", hours_ago=75, lang="ms",
         title="BMW Group Malaysia tambah 50 pengecas pantas di seluruh negara",
         body="BMW Group Malaysia akan menambah 50 pengecas pantas untuk kenderaan elektrik dalam tempoh setahun.",
         verdicts={"bmw": v(R, "positive", "EV charging expansion in Malaysia (Malay coverage).", "ev", "charging")}),
    dict(key="bmw-service-complaint", source="news", platform="web", outlet="FMT", hours_ago=90,
         title="Readers say BMW service costs in Malaysia are too expensive",
         body="Letters to the editor: owners argue that BMW service packages in Malaysia are expensive after the "
              "free maintenance period ends.",
         verdicts={"bmw": v(R, "negative", "Complaints about service costs in Malaysia.", "aftersales", "pricing")}),
    dict(key="bmw-i5-taxi", source="news", platform="web", outlet="The Edge", hours_ago=100,
         title="BMW i5 joins premium ride-hailing fleet in Kuala Lumpur",
         body="A premium ride-hailing operator has added 30 units of the BMW i5 in Kuala Lumpur, Malaysia.",
         verdicts={"bmw": v(R, "neutral", "Fleet deal involving BMW i5 in KL.", "fleet", "ev")}),
    dict(key="bmw-mini-word", source="news", platform="web", outlet="NST", hours_ago=34,
         title="Mini budget: BMW owners club hosts charity drive in Malaysia",
         body="An owners club ran a mini charity drive in Malaysia; the event was not organised by the company.",
         verdicts={"bmw": v(U, "neutral", "Owners club event, unclear if BMW Group Malaysia is involved.", "community")}),
    dict(key="bmw-rental", source="news", platform="web", outlet="Mudah Motoring", hours_ago=40,
         title="For rent in Malaysia: BMW X1 weekly rates from RM900",
         body="Rental listing. BMW X1 available for weekly rental in Kuala Lumpur, Malaysia.",
         verdicts={"bmw": v(X, "neutral", "Rental listing, not coverage.", "listing")}),
    dict(key="bmw-used", source="news", platform="web", outlet="Carlist", hours_ago=48,
         title="Used BMW 5 Series for sale in Malaysia, low mileage",
         body="Classified: used BMW 5 Series, 2019, Malaysia, full service record.",
         verdicts={"bmw": v(X, "neutral", "Used-car classified listing.", "listing")}),
    dict(key="bmw-global", source="news", platform="web", outlet="Reuters (syndicated)", hours_ago=12, my=False,
         title="BMW Group reports third-quarter deliveries in Germany",
         body="BMW Group said deliveries rose in Germany and China during the quarter.",
         verdicts={}),  # not a Malaysian source: Boolean AND country:my excludes it
    dict(key="bmw-david-kim", source="news", platform="web", outlet="The Star", hours_ago=58,
         title="David Kim wins Malaysia chess open; BMW sponsor not involved",
         body="Korean player David Kim won the open in Malaysia. A BMW was offered as a raffle prize by a dealer.",
         verdicts={"bmw": v(U, "neutral", "Name matches a spokesperson but likely an unrelated person.", "people")}),
    dict(key="bmw-weather", source="news", platform="web", outlet="Bernama", hours_ago=8,
         title="Heavy rain expected across Klang Valley this weekend",
         body="The Malaysian Meteorological Department forecasts thunderstorms.", verdicts={}),
    dict(key="bmw-mercedes", source="news", platform="web", outlet="paultan.org", hours_ago=15,
         title="Mercedes-Benz Malaysia reports record EV sales",
         body="Mercedes-Benz Malaysia sold a record number of EVs this year.", verdicts={}),

    # ------------------------------------------------------------------ Zurich news
    dict(key="zur-zbuddy", source="news", platform="web", outlet="The Edge", hours_ago=6,
         title="Zurich Malaysia launches Z Buddy app for young drivers",
         body="Zurich Malaysia introduced Z Buddy, a mobile companion offering roadside help and claims tracking.",
         verdicts={"zurich": v(R, "positive", "Product launch by Zurich Malaysia.", "launch", "digital")}),
    dict(key="zur-takaful-plan", source="news", platform="web", outlet="Bernama", hours_ago=22,
         title="Zurich Takaful introduces new family protection plan",
         body="Zurich Takaful Malaysia has launched a family takaful plan with flexible contributions.",
         verdicts={"zurich": v(R, "positive", "New Zurich Takaful product.", "takaful", "launch")}),
    dict(key="zur-bnm", source="news", platform="web", outlet="The Star", hours_ago=36,
         title="Bank Negara approves Zurich licence restructuring",
         body="Bank Negara Malaysia has approved a restructuring of Zurich's general insurance licence in Malaysia.",
         verdicts={"zurich": v(R, "neutral", "Regulatory approval involving Zurich in Malaysia.", "regulation")}),
    dict(key="zur-edumax", source="news", platform="web", outlet="Malay Mail", hours_ago=50,
         title="Parents turn to Zurich EduMax as tuition costs rise",
         body="Financial planners say products like Zurich EduMax are popular with Malaysian parents.",
         verdicts={"zurich": v(R, "positive", "Coverage of a Zurich education product.", "product")}),
    dict(key="zur-claims", source="news", platform="web", outlet="FMT", hours_ago=64,
         title="Flood victims say Zurich claims in Malaysia are slow",
         body="Some policyholders affected by floods in Kelantan say their Zurich claims in Malaysia have taken months.",
         verdicts={"zurich": v(R, "negative", "Complaints about slow flood claims.", "claims", "floods")}),
    dict(key="zur-malay", source="news", platform="web", outlet="Sinar Harian", hours_ago=80, lang="ms",
         title="Zurich General Takaful Malaysia lancar kempen kesedaran banjir",
         body="Zurich General Takaful Malaysia melancarkan kempen kesedaran banjir di Pantai Timur.",
         verdicts={"zurich": v(R, "positive", "CSR flood awareness campaign (Malay coverage).", "csr", "takaful")}),
    dict(key="zur-industry", source="news", platform="web", outlet="The Edge", hours_ago=96,
         title="PIAM: general insurers in Malaysia see premium growth; Zurich among top five",
         body="PIAM data shows general insurers grew premiums; Zurich is among the top five in Malaysia.",
         verdicts={"zurich": v(R, "neutral", "Industry ranking including Zurich in Malaysia.", "industry")}),
    dict(key="zur-cares", source="news", platform="web", outlet="NST", hours_ago=110,
         title="Zurich Cares volunteers rebuild school library in Sabah",
         body="Volunteers from the Zurich Cares programme helped rebuild a rural school library in Sabah.",
         verdicts={"zurich": v(R, "positive", "CSR activity under Zurich Cares.", "csr")}),
    dict(key="zur-teresa", source="news", platform="web", outlet="The Star", hours_ago=28,
         title="Teresa Wong speaks on insurance literacy at youth forum",
         body="Teresa Wong urged young Malaysians to understand insurance before buying a policy.",
         verdicts={"zurich": v(U, "neutral", "Name matches a Zurich spokesperson; employer not stated.", "people")}),
    dict(key="zur-group-global", source="news", platform="web", outlet="Bloomberg (syndicated)", hours_ago=18,
         title="Zurich Insurance Group lifts targets; Malaysia unit mentioned briefly",
         body="Zurich Insurance Group raised its targets. Asia growth was led by several markets including Malaysia "
              "and Indonesia among many others.",
         verdicts={"zurich": v(U, "neutral", "Global group news with only a passing Malaysian mention.", "group")}),
    dict(key="zur-swiss-weather", source="news", platform="web", outlet="Travel wire", hours_ago=9,
         title="Snow in Zurich delays Malaysian tour groups",
         body="Heavy snow in Zurich delayed several Malaysian tour groups on Tuesday.",
         verdicts={"zurich": v(X, "neutral", "About the Swiss city, not Zurich Malaysia.", "noise")}),
    # Swiss noise that the NOT block removes (used in the demo: delete the NOT block, save, see these appear)
    dict(key="zur-airport", source="news", platform="web", outlet="The Star", hours_ago=14,
         title="Malaysia Airlines adds more flights to Zurich Airport",
         body="Malaysia Airlines will add three weekly flights from Kuala Lumpur to Zurich Airport.", verdicts={}),
    dict(key="zur-fc", source="news", platform="web", outlet="Stadium Astro", hours_ago=24,
         title="FC Zürich beat Malaysian side in pre-season friendly",
         body="FC Zürich defeated a Malaysian club 3-1 in Kuala Lumpur.", verdicts={}),
    dict(key="zur-classic", source="news", platform="web", outlet="NST", hours_ago=38,
         title="Zurich Classic: Malaysian golfer makes the cut",
         body="A Malaysian golfer made the cut at the Zurich Classic in New Orleans.", verdicts={}),
    dict(key="zur-lake", source="news", platform="web", outlet="Malay Mail", hours_ago=54,
         title="Malaysian tourists flock to Lake Zurich for autumn colours",
         body="Lake Zurich has become a favourite autumn destination for Malaysian travellers.", verdicts={}),
    dict(key="zur-switzerland", source="news", platform="web", outlet="Says", hours_ago=66,
         title="Holiday guide: Zurich, Switzerland, for Malaysian families",
         body="What to see in Zurich, Switzerland, with kids. Tips for Malaysian families on a budget.", verdicts={}),

    # ------------------------------------------------------------------ social
    dict(key="ig-bmw-ix3", source="social", platform="instagram", outlet="bmwmalaysia", hours_ago=4,
         title="The new BMW iX3 is here. Built in Malaysia, for Malaysia. #BMWMalaysia",
         body="The new BMW iX3 is here. Built in Malaysia, for Malaysia. Book your test drive today. #BMWMalaysia",
         metrics={"likes": 4820, "comments": 213, "views": 61200,
                  "top_comments": [{"author": "carfan_my", "text": "Finally! What's the range?"},
                                   {"author": "jess.drives", "text": "Test drive booked 🙌"}]},
         verdicts={"bmw": v(R, "positive", "Official BMW Malaysia launch post.", "launch", "ev")}),
    dict(key="tt-bmw-m340i", source="social", platform="tiktok", outlet="@kl.carspotter", hours_ago=16,
         title="Spotted a BMW M3 Competition in Bangsar, Malaysia 🇲🇾 sound on!",
         body="Spotted a BMW M3 Competition in Bangsar, Malaysia 🇲🇾 sound on! #BMWMalaysia #carspotting",
         metrics={"likes": 18200, "comments": 640, "views": 402000, "shares": 1210, "saves": 980},
         verdicts={"bmw": v(R, "positive", "Viral local fan content about a BMW M model.", "fans", "m")}),
    dict(key="fb-mini-event", source="social", platform="facebook", outlet="MINI Malaysia", hours_ago=29,
         title="MINI Malaysia Owners Day this Saturday at Sepang!",
         body="MINI Malaysia Owners Day this Saturday at Sepang. Track sessions, food trucks and the new MINI Aceman.",
         metrics={"likes": 1320, "comments": 88, "shares": 140},
         verdicts={"bmw": v(R, "positive", "Official MINI Malaysia event post.", "event", "mini")}),
    dict(key="yt-bmw-review", source="social", platform="youtube", outlet="Malaysian Motoring TV", hours_ago=46,
         title="BMW X5 xDrive50e Malaysia review: is the PHEV worth it?",
         body="Full review of the BMW X5 xDrive50e in Malaysia: pricing, range, and running costs.",
         metrics={"views": 85400, "likes": 2100, "comments": 312,
                  "top_comments": [{"author": "Ahmad R", "text": "Great review, the electric range is impressive."},
                                   {"author": "W. Lee", "text": "Service costs are my only worry."}]},
         verdicts={"bmw": v(R, "positive", "Local YouTube review of the X5 PHEV.", "review", "phev")}),
    dict(key="tt-bmw-complaint", source="social", platform="tiktok", outlet="@angry.owner.my", hours_ago=33,
         title="My BMW service bill in Malaysia was RM6,000 😤 not worth it?",
         body="My BMW service bill in Malaysia was RM6,000. Is it really not worth it? #BMWMalaysia",
         metrics={"likes": 9400, "comments": 1830, "views": 210000, "shares": 640},
         verdicts={"bmw": v(R, "negative", "Viral complaint about service costs in Malaysia.", "aftersales", "pricing")}),
    dict(key="ig-motorrad", source="social", platform="instagram", outlet="bmwmotorradmalaysia", hours_ago=58,
         title="Make life a ride. BMW Motorrad Malaysia GS Trophy qualifiers open now.",
         body="Make life a ride. BMW Motorrad Malaysia GS Trophy qualifiers are open now.",
         metrics={"likes": 2210, "comments": 74, "views": 19800},
         verdicts={"bmw": v(R, "positive", "Official Motorrad Malaysia event post.", "motorrad", "event")}),
    dict(key="ig-zurich-raya", source="social", platform="instagram", outlet="zurichmalaysia", hours_ago=10,
         title="Care For What Matters: our Raya road safety tips #ZurichMalaysia",
         body="Care For What Matters: balik kampung safely this Raya with our road safety checklist. #ZurichMalaysia",
         metrics={"likes": 1650, "comments": 41, "views": 22300},
         verdicts={"zurich": v(R, "positive", "Official Zurich Malaysia campaign post.", "campaign", "road safety")}),
    dict(key="fb-zurich-claims", source="social", platform="facebook", outlet="Zurich Malaysia", hours_ago=27,
         title="Update on flood claims support for Kelantan and Terengganu",
         body="Zurich Malaysia update: our mobile claims teams are in Kelantan and Terengganu to speed up flood claims.",
         metrics={"likes": 640, "comments": 212, "shares": 95},
         verdicts={"zurich": v(R, "neutral", "Zurich Malaysia responds on flood claims.", "claims", "floods")}),
    dict(key="tt-zurich-explainer", source="social", platform="tiktok", outlet="@duit.smart", hours_ago=41,
         title="Takaful vs insurance explained in 60 seconds (feat. Zurich Takaful)",
         body="Takaful vs insurance explained in 60 seconds. Example plans from Zurich Takaful and others.",
         metrics={"likes": 5300, "comments": 220, "views": 98000, "shares": 410, "saves": 1500},
         verdicts={"zurich": v(R, "neutral", "Finfluencer explainer mentioning Zurich Takaful.", "education", "takaful")}),
    dict(key="yt-zurich-ad", source="social", platform="youtube", outlet="Zurich Malaysia", hours_ago=73,
         title="Zurich Malaysia | Ready For Every Change (Raya 2026)",
         body="Zurich Malaysia presents Ready For Every Change, our Raya 2026 film.",
         metrics={"views": 312000, "likes": 4100, "comments": 180},
         verdicts={"zurich": v(R, "positive", "Official Zurich Malaysia campaign film.", "campaign")}),
    dict(key="ig-zurich-swiss", source="social", platform="instagram", outlet="wanderlust.my", hours_ago=21,
         title="Zurich old town at dusk ✨ Malaysian abroad",
         body="Zurich old town at dusk. Missing Malaysia food though! #travel #switzerland",
         metrics={"likes": 320, "comments": 12},
         verdicts={"zurich": v(X, "neutral", "Travel post about the Swiss city.", "noise")}),
]

BRIEFS = {
    "bmw": (
        "- Launch momentum: the locally assembled iX3 and lower X5 xDrive50e pricing led coverage, with paultan.org "
        "and Carlist carrying the main stories and strong engagement on BMW Malaysia's Instagram launch post.\n"
        "- Sentiment is mostly positive, driven by product launches, the EV charging expansion and MINI's new Penang "
        "showroom.\n"
        "- Risk: aftersales cost is the main negative theme, from FMT letters and a viral TikTok complaint about a "
        "RM6,000 service bill (210K views).\n"
        "- Recall repair delays reported by The Star could escalate if parts shortages continue; worth a holding "
        "statement.\n"
        "- Recommended action: publish clear service-package pricing and recall timelines, and brief friendly "
        "motoring media before the weekend."
    ),
    "zurich": (
        "- Product news led: the Z Buddy app launch and a new Zurich Takaful family plan were covered by The Edge and "
        "Bernama.\n"
        "- Sentiment is positive overall, helped by the Ready For Every Change campaign film (312K YouTube views) and "
        "Zurich Cares CSR coverage.\n"
        "- Risk: flood-claim delays in Kelantan are the main negative story (FMT), with high comment volume on "
        "Zurich Malaysia's Facebook update.\n"
        "- The Boolean exclusions removed Swiss noise (airport, FC Zürich, Zurich Classic, Lake Zurich) before any "
        "AI cost.\n"
        "- Recommended action: share concrete claims turnaround figures and pair them with the mobile claims team "
        "story."
    ),
}

TRIAGE_EXAMPLES = [
    ("bmw", "irrelevant", "BMW X3 for rent in Johor, daily rates", "Mudah Motoring"),
    ("bmw", "relevant", "BMW Group Malaysia appoints new head of aftersales", "The Star"),
    ("zurich", "irrelevant", "Zurich Film Festival opens with Malaysian short film", "Malay Mail"),
]
