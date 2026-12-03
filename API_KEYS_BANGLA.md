# API key ও প্রথম run

প্রথমে `brand-screening` folder-এ গিয়ে `./setup.sh` চালাও। এটা Python virtual environment বানাবে এবং `.env` তৈরি করবে।

- **Gemini** থেকে AI নাম ও ভাষার প্রাথমিক নোট আসে। Google AI Studio থেকে key নিয়ে `.env`-এ `GEMINI_API_KEY=`-এর পরে বসাও। [Google AI Studio](https://aistudio.google.com/app/apikey)
- **SerpApi** থেকে Google result links আসে। Key নিয়ে `SERPAPI_API_KEY=`-এর পরে বসাও। Google-এর পুরোনো Custom Search API নতুন account নেয় না। [SerpApi](https://serpapi.com/) · [Google-এর API notice](https://developers.google.com/custom-search/v1/overview)
- **Companies House** UK company search-এর জন্য optional। Key থাকলে `COMPANIES_HOUSE_API_KEY=`-এ বসাও। [Companies House](https://developer.company-information.service.gov.uk/get-started)

- **Australia ABN Lookup**-এর জন্য optional `ABN_LOOKUP_GUID` ব্যবহার করো। ABN search থেকে একই বা কাছাকাছি ব্যবসার নাম আসে। নিবন্ধনের availability ASIC-এ আলাদা করে দেখো। [ABN Lookup](https://abr.business.gov.au/Tools/WebServices/1000) · [ASIC](https://www.asic.gov.au/online-services/search-asic-registers/business-names-register)

Key সরাসরি `.env`-এ রাখো। ফাইলটা client-কে পাঠিও না। Paid API চালানোর আগে account-এর quota ও billing দেখে নাও।

**Key ছাড়াই demo দেখতে** `.venv/bin/python main.py --demo` চালাও। Report পাবে `runs/demo/` folder-এ।

**Live project চালাতে** `.venv/bin/python main.py --out runs/client-name` চালাও। মাঝপথে বন্ধ হলে একই command দিয়ে resume করো।

**RDAP দিয়ে আগে domain দেখতে** `.venv/bin/python main.py --seed --out runs/domain-pilot` চালাও। API keys ছাড়া Google এবং language checks review queue-তে থাকবে। Registered domain এবং registry-তে record না পাওয়া দুইটা আলাদা outcome।
