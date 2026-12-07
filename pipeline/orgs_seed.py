"""Curated organization seed rows and provider-name resolution.

Covers the frontier/API-era commercial labs, the systematically swept
Chinese labs, and Korean, Japanese and other open-weight publishers.
`PROVIDER_TO_ORG` maps vendor prefixes and provider slugs observed in
Tier-1 sources to stable org_ids; models from unmapped
providers are not loaded into core tables (they remain visible in
matched_models.csv and the review queue).
"""

from __future__ import annotations


def _org(org_id, canonical, short, aliases, country, org_type,
         epoch_name="", parent="", notes=""):
    return {
        "org_id": org_id,
        "canonical_name": canonical,
        "short_name": short,
        "aliases": aliases,
        "parent_org_id": parent,
        "country": country,
        "org_type": org_type,
        "is_active": "true",
        "epoch_org_name": epoch_name,
        "notes": notes,
    }


SEED_ORGS = [
    # --- US / EU / other commercial labs ---
    _org("openai", "OpenAI", "OpenAI", "OpenAI Inc|OpenAI LP", "US", "ai_lab", "OpenAI"),
    _org("anthropic", "Anthropic", "Anthropic", "Anthropic PBC", "US", "ai_lab", "Anthropic"),
    _org("google", "Google", "Google", "Alphabet|Google LLC", "US", "big_tech", "Google"),
    _org("google-deepmind", "Google DeepMind", "DeepMind",
         "DeepMind|Google Brain|Google AI", "GB", "ai_lab", "Google DeepMind", parent="google"),
    _org("meta", "Meta", "Meta",
         "Meta AI|Facebook|Facebook AI Research|FAIR|Meta Platforms|Meta Superintelligence Labs",
         "US", "big_tech", "Meta AI"),
    _org("mistral", "Mistral AI", "Mistral", "Mistral|mistralai", "FR", "startup", "Mistral AI"),
    _org("xai", "xAI", "xAI", "x.ai|X AI", "US", "ai_lab", "xAI"),
    _org("cohere", "Cohere", "Cohere", "Cohere Inc|Cohere For AI|CohereLabs|C4AI",
         "CA", "startup", "Cohere"),
    _org("amazon", "Amazon", "Amazon", "AWS|Amazon Web Services|Amazon AGI|Nova",
         "US", "big_tech", "Amazon"),
    _org("microsoft", "Microsoft", "Microsoft", "Microsoft Research|MSR|Azure AI",
         "US", "big_tech", "Microsoft"),
    _org("nvidia", "NVIDIA", "NVIDIA", "Nvidia", "US", "big_tech", "NVIDIA"),
    _org("ai21", "AI21 Labs", "AI21", "AI21|Jamba", "IL", "startup", "AI21 Labs"),
    _org("ibm", "IBM", "IBM", "IBM Research|Granite", "US", "big_tech", "IBM"),
    _org("databricks", "Databricks", "Databricks", "MosaicML|Mosaic ML", "US", "startup", "Databricks"),
    _org("snowflake", "Snowflake", "Snowflake", "Snowflake AI Research", "US", "big_tech", "Snowflake"),
    _org("perplexity", "Perplexity AI", "Perplexity", "Perplexity", "US", "startup", "Perplexity"),
    _org("reka", "Reka AI", "Reka", "Reka", "US", "startup", "Reka AI"),
    _org("liquid-ai", "Liquid AI", "Liquid AI", "LiquidAI|LFM", "US", "startup", "Liquid AI"),
    _org("nous-research", "Nous Research", "Nous", "NousResearch|Hermes", "US", "startup", "Nous Research"),
    _org("allenai", "Allen Institute for AI", "AI2", "AI2|Ai2|OLMo|Tulu", "US", "nonprofit",
         "Allen Institute for AI"),
    _org("tii", "Technology Innovation Institute", "TII", "TII|Falcon|tiiuae", "AE",
         "government", "Technology Innovation Institute"),
    _org("huggingface", "Hugging Face", "Hugging Face", "HuggingFace|HuggingFaceTB|SmolLM",
         "US", "startup", "Hugging Face"),
    _org("eleutherai", "EleutherAI", "EleutherAI", "Eleuther AI", "US", "nonprofit", "EleutherAI"),
    _org("stability", "Stability AI", "Stability", "StabilityAI|StableLM", "GB", "startup",
         "Stability AI"),
    _org("apple", "Apple", "Apple", "Apple Inc|Apple Intelligence|OpenELM", "US", "big_tech", "Apple"),
    _org("salesforce", "Salesforce", "Salesforce", "Salesforce Research|Salesforce AI Research|xGen",
         "US", "big_tech", "Salesforce"),
    _org("servicenow", "ServiceNow", "ServiceNow", "ServiceNow AI|ServiceNow-AI|Apriel",
         "US", "big_tech", "ServiceNow"),
    _org("arcee", "Arcee AI", "Arcee", "Arcee|arcee-ai|Trinity", "US", "startup", "Arcee AI"),
    _org("prime-intellect", "Prime Intellect", "Prime Intellect", "PrimeIntellect|INTELLECT",
         "US", "startup", "Prime Intellect"),
    _org("zyphra", "Zyphra", "Zyphra", "Zamba", "US", "startup", "Zyphra"),
    _org("writer", "Writer", "Writer", "Writer Inc|Palmyra", "US", "startup", "Writer"),
    _org("perceptron", "Perceptron", "Perceptron", "Perceptron AI|Perceptron Inc|Isaac",
         "US", "startup"),
    _org("reflection", "Reflection AI", "Reflection", "ReflectionAI|Beam", "US", "startup"),
    _org("marin", "Marin", "Marin", "Marin Community|marin-community|Open Athena", "US",
         "nonprofit", notes="open lab releasing data, code and weights"),
    _org("nex-agi", "Nex AGI", "Nex", "Nex|nex-agi", "", "startup",
         notes="country not stated in the sources read"),
    _org("inception-labs", "Inception Labs", "Inception", "Inception|Mercury", "US", "startup",
         "Inception Labs"),
    _org("thinking-machines", "Thinking Machines Lab", "Thinking Machines",
         "Thinking Machines|thinkingmachines|Inkling", "US", "startup", "Thinking Machines"),
    _org("poolside", "Poolside", "Poolside", "poolside|Laguna", "US", "startup", "Poolside"),
    _org("bigscience", "BigScience", "BigScience", "BigScience Workshop|BLOOM", "", "academic",
         "BigScience"),
    _org("tinyllama", "TinyLlama", "TinyLlama", "TinyLlama Project|SUTD StatNLP", "SG", "academic"),
    _org("aleph-alpha", "Aleph Alpha", "Aleph Alpha", "Aleph-Alpha|Pharia|Luminous", "DE", "startup",
         "Aleph Alpha"),
    _org("kyutai", "Kyutai", "Kyutai", "Kyutai Labs|Helium", "FR", "nonprofit", "Kyutai"),
    _org("swiss-ai", "Swiss AI Initiative", "Swiss AI", "Apertus|ETH Zurich|EPFL|CSCS", "CH",
         "academic"),
    _org("sber", "Sber", "Sber", "Sberbank|SberDevices|GigaChat|ai-sage", "RU", "big_tech", "Sber"),
    _org("yandex", "Yandex", "Yandex", "YandexGPT|Alice AI", "RU", "big_tech", "Yandex"),
    _org("mbzuai", "Mohamed bin Zayed University of Artificial Intelligence", "MBZUAI",
         "MBZUAI|K2 Think|LLM360|Institute of Foundation Models", "AE", "academic",
         "Mohamed bin Zayed University of Artificial Intelligence (MBZUAI)"),
    _org("sarvam", "Sarvam AI", "Sarvam", "Sarvam|sarvamai", "IN", "startup", "Sarvam"),

    # Korean and Japanese labs.
    _org("lg", "LG AI Research", "LG AI Research", "LG|LGAI|EXAONE", "KR", "big_tech",
         "LG AI Research"),
    _org("naver", "NAVER", "NAVER", "Naver|NAVER Cloud|Naver Clova|HyperCLOVA X", "KR", "big_tech",
         "NAVER"),
    _org("kakao", "Kakao", "Kakao", "Kakao Corp|kakaocorp|Kanana", "KR", "big_tech", "Kakao"),
    _org("upstage", "Upstage", "Upstage", "Upstage AI|Solar", "KR", "startup", "Upstage"),
    _org("motif-technologies", "Motif Technologies", "Motif", "Motif", "KR", "startup"),
    _org("sakana", "Sakana AI", "Sakana", "Sakana|SakanaAI|Fugu", "JP", "startup"),
    _org("pfn", "Preferred Networks", "PFN", "Preferred Networks Inc|PFN|PLaMo|pfnet", "JP",
         "startup", "Preferred Networks Inc"),
    _org("rinna", "rinna", "rinna", "rinna Co.", "JP", "startup", "rinna"),

    # Chinese labs swept on purpose.
    _org("alibaba", "Alibaba Cloud", "Alibaba",
         "Qwen Team|Tongyi Lab|Alibaba DAMO|Tongyi Qianwen|Alibaba Group|Qwen",
         "CN", "big_tech", "Alibaba"),
    _org("deepseek", "DeepSeek", "DeepSeek", "DeepSeek-AI|deepseek-ai|High-Flyer",
         "CN", "ai_lab", "DeepSeek"),
    _org("moonshot", "Moonshot AI", "Moonshot", "Kimi|moonshotai|Moonshot", "CN", "startup",
         "Moonshot AI"),
    _org("zhipu", "Zhipu AI", "Zhipu", "Z.ai|z-ai|ZhipuAI|THUDM|GLM|Zhipu",
         "CN", "startup", "Zhipu AI"),
    _org("baidu", "Baidu", "Baidu", "ERNIE|Baidu AI|Wenxin|PaddlePaddle", "CN", "big_tech", "Baidu"),
    _org("tencent", "Tencent", "Tencent", "Hunyuan|Tencent AI Lab", "CN", "big_tech", "Tencent"),
    _org("minimax", "MiniMax", "MiniMax", "MiniMaxAI|MiniMax AI", "CN", "startup", "MiniMax"),
    _org("bytedance", "ByteDance", "ByteDance", "Doubao|ByteDance Seed|Seed|Volcano Engine",
         "CN", "big_tech", "ByteDance"),
    _org("meituan", "Meituan", "Meituan", "LongCat|meituan-longcat", "CN", "big_tech", "Meituan"),
    _org("xiaomi", "Xiaomi", "Xiaomi", "MiMo|XiaomiMiMo", "CN", "big_tech", "Xiaomi"),
    _org("01ai", "01.AI", "01.AI", "01-ai|Yi|Zero One AI|LingYiWanWu", "CN", "startup", "01.AI"),
    _org("baichuan", "Baichuan AI", "Baichuan", "Baichuan Intelligence|baichuan-inc",
         "CN", "startup", "Baichuan"),
    _org("iflytek", "iFlytek", "iFlytek", "iFLYTEK|Spark|Xinghuo", "CN", "big_tech", "iFLYTEK"),
    _org("stepfun", "StepFun", "StepFun", "Step|stepfun-ai|Jieyue Xingchen", "CN", "startup",
         "StepFun"),
    _org("shanghai-ai-lab", "Shanghai AI Laboratory", "Shanghai AI Lab",
         "InternLM|Shanghai Artificial Intelligence Laboratory|OpenGVLab", "CN", "academic",
         "Shanghai AI Laboratory"),
    _org("openbmb", "OpenBMB", "OpenBMB", "MiniCPM|ModelBest|Mianbi", "CN", "academic", "OpenBMB"),
    _org("ieit", "IEIT Systems", "IEIT", "Inspur|Yuan|IEITYuan", "CN", "big_tech", "IEIT Systems"),
    _org("skywork", "Skywork", "Skywork", "Kunlun|Kunlun Tech|SkyworkAI", "CN", "big_tech",
         "Skywork"),
    _org("rwkv", "RWKV Foundation", "RWKV", "BlinkDL|RWKV Project", "", "nonprofit",
         "RWKV Foundation"),
    _org("ant-group", "Ant Group", "Ant Group", "Ling|Bailing|inclusionAI|Ant Ling",
         "CN", "big_tech", "Ant Group"),
    _org("sensetime", "SenseTime", "SenseTime", "SenseNova|sensenova", "CN", "big_tech", "SenseTime"),
    _org("rednote", "Xiaohongshu", "RedNote", "Xiaohongshu|Dots Studio|rednote hilab|dots",
         "CN", "big_tech"),
    _org("kuaishou", "Kuaishou", "Kuaishou", "Kuaishou Technology|Kwai|Kwaipilot|Keye",
         "CN", "big_tech", "Kuaishou Technology"),
    # Small releases that publish training data and code. Country and type
    # are filled only where the cards, license or paper state them.
    _org("m-a-p", "Multimodal Art Projection", "M-A-P", "M-A-P|MAP-Neo|CT-LLM", "", "nonprofit",
         notes="open-source research community; country not stated in the sources read"),
    _org("chuxin", "ChuXin", "ChuXin", "chuxin-llm", "", "",
         notes="no institution or country stated on the cards or in the report"),
    _org("inf-tech", "INF Technology", "INF", "INF Technology (Shanghai)|inftech.ai|infly|OpenCoder",
         "CN", "startup"),
    _org("steel-llm", "Steel-LLM", "Steel-LLM", "zhanshijin|gqszhanshijin", "CN", "",
         notes="personal project; the report's authors list Tsinghua University, BUPT and CASIA"),
]

# Vendor prefixes / provider slugs (lowercased) observed in Tier-1 sources.
PROVIDER_TO_ORG = {
    "openai": "openai", "azure-openai": "openai",
    "anthropic": "anthropic", "claude": "anthropic",
    "google": "google", "google-vertex": "google", "google-ai-studio": "google",
    "gemini": "google", "vertex": "google", "google-deepmind": "google-deepmind",
    "meta": "meta", "meta-llama": "meta", "meta-models": "meta", "facebook": "meta",
    "llama": "meta",
    "mistral": "mistral", "mistralai": "mistral",
    "xai": "xai", "x-ai": "xai", "grok": "xai",
    "cohere": "cohere", "coherelabs": "cohere", "cohereforai": "cohere",
    "amazon": "amazon", "amazon-bedrock": "amazon", "bedrock": "amazon", "nova": "amazon",
    "microsoft": "microsoft", "azure": "microsoft", "phi": "microsoft",
    "nvidia": "nvidia",
    "ai21": "ai21",
    "ibm": "ibm", "ibm-granite": "ibm", "watsonx": "ibm",
    "databricks": "databricks", "mosaicml": "databricks",
    "snowflake": "snowflake",
    "perplexity": "perplexity",
    "reka": "reka", "rekaai": "reka",
    "liquid": "liquid-ai", "liquidai": "liquid-ai",
    "nousresearch": "nous-research", "nous": "nous-research",
    "allenai": "allenai", "allen-ai": "allenai", "ai2": "allenai",
    "tii": "tii", "tiiuae": "tii",
    "huggingface": "huggingface", "huggingfaceh4": "huggingface", "huggingfacetb": "huggingface",
    "eleutherai": "eleutherai",
    "stabilityai": "stability", "stability-ai": "stability",
    # Chinese labs
    "alibaba": "alibaba", "alibaba-cn": "alibaba", "alibaba-intl": "alibaba",
    "qwen": "alibaba", "tongyi": "alibaba",
    "deepseek": "deepseek", "deepseek-ai": "deepseek",
    "moonshot": "moonshot", "moonshotai": "moonshot", "kimi": "moonshot",
    "zhipu": "zhipu", "zhipuai": "zhipu", "z-ai": "zhipu", "zai-org": "zhipu",
    "thudm": "zhipu", "glm": "zhipu",
    "baidu": "baidu", "ernie": "baidu", "wenxin": "baidu",
    "tencent": "tencent", "hunyuan": "tencent",
    "minimax": "minimax", "minimaxai": "minimax",
    "bytedance": "bytedance", "bytedance-seed": "bytedance", "doubao": "bytedance",
    "seed": "bytedance", "volcengine": "bytedance",
    "meituan": "meituan", "meituan-longcat": "meituan", "longcat": "meituan",
    "xiaomi": "xiaomi", "xiaomimimo": "xiaomi", "mimo": "xiaomi",
    "01-ai": "01ai", "01ai": "01ai", "yi": "01ai",
    "baichuan": "baichuan", "baichuan-inc": "baichuan",
    "iflytek": "iflytek", "iflytekspark": "iflytek", "spark": "iflytek",
    "stepfun": "stepfun", "stepfun-ai": "stepfun", "step": "stepfun",
    "internlm": "shanghai-ai-lab", "shanghai-ai-lab": "shanghai-ai-lab",
    "opengvlab": "shanghai-ai-lab",
    "openbmb": "openbmb", "minicpm": "openbmb",
    "ieit": "ieit", "ieityuan": "ieit", "inspur": "ieit", "yuan": "ieit",
    "skywork": "skywork", "skyworkai": "skywork", "kunlun": "skywork",
    "rwkv": "rwkv", "blinkdl": "rwkv",
    "ant": "ant-group", "ant-group": "ant-group", "inclusionai": "ant-group",
    "ling": "ant-group", "bailing": "ant-group",
    "sensenova": "sensetime", "sensetime": "sensetime",
    "kwaipilot": "kuaishou", "kwai-keye": "kuaishou", "kuaishou": "kuaishou", "keye": "kuaishou",
    # Other labs
    "apple": "apple", "openelm": "apple",
    "salesforce": "salesforce", "xgen": "salesforce",
    "servicenow": "servicenow", "servicenow-ai": "servicenow", "apriel": "servicenow",
    "arcee": "arcee", "arcee-ai": "arcee", "trinity": "arcee",
    "primeintellect": "prime-intellect", "prime-intellect": "prime-intellect",
    "intellect": "prime-intellect",
    "zyphra": "zyphra", "zamba": "zyphra",
    "writer": "writer", "palmyra": "writer",
    "inception": "inception-labs", "mercury": "inception-labs",
    "thinkingmachines": "thinking-machines", "inkling": "thinking-machines",
    "poolside": "poolside", "laguna": "poolside",
    "bigscience": "bigscience", "bloom": "bigscience", "bloomz": "bigscience",
    "tinyllama": "tinyllama",
    "aleph-alpha": "aleph-alpha", "pharia": "aleph-alpha",
    "kyutai": "kyutai", "helium": "kyutai",
    "swiss-ai": "swiss-ai", "apertus": "swiss-ai",
    "sber": "sber", "ai-sage": "sber", "gigachat": "sber",
    "yandex": "yandex", "yandexgpt": "yandex",
    "mbzuai": "mbzuai", "llm360": "mbzuai", "ifm": "mbzuai",
    "perceptron": "perceptron", "perceptronai": "perceptron",
    "reflection": "reflection", "reflection-ai": "reflection",
    "marin-community": "marin", "marin": "marin",
    "nex-agi": "nex-agi",
    "m-a-p": "m-a-p", "chuxin-llm": "chuxin", "infly": "inf-tech",
    "gqszhanshijin": "steel-llm",
    "sarvam": "sarvam", "sarvamai": "sarvam",
    "motif-technologies": "motif-technologies", "motif": "motif-technologies",
    "dots-studio": "rednote", "rednote": "rednote", "rednote-hilab": "rednote",
    "lgai-exaone": "lg", "lgai": "lg", "exaone": "lg",
    "naver": "naver", "naver-hyperclovax": "naver", "hyperclovax": "naver",
    "kakao": "kakao", "kakaocorp": "kakao", "kanana": "kakao",
    "upstage": "upstage", "solar": "upstage",
    "sakana": "sakana", "sakanaai": "sakana", "fugu": "sakana",
    "pfnet": "pfn", "plamo": "pfn",
    "rinna": "rinna",
    # Family-name tokens (used when no curated vendor namespace is present)
    "gpt": "openai", "claude": "anthropic", "gemma": "google",
    "mixtral": "mistral", "ministral": "mistral", "codestral": "mistral",
    "devstral": "mistral", "pixtral": "mistral", "voxtral": "mistral",
    "magistral": "mistral", "command": "cohere", "granite": "ibm",
    "olmo": "allenai", "tulu": "allenai", "falcon": "tii",
    "smollm": "huggingface", "jamba": "ai21", "dbrx": "databricks",
    "arctic": "snowflake", "sonar": "perplexity", "hermes": "nous-research",
    "qwq": "alibaba", "qvq": "alibaba", "nemotron": "nvidia", "minitron": "nvidia",
}

# Family names that unambiguously belong to one lab. A name built from one
# of these under another lab's namespace is a mirror (when the family opens
# the name and the publisher is not named) or a derivative (otherwise).
# "gpt" is absent on purpose: GPT-NeoX, GPT-J and BioGPT are not OpenAI's.
FOREIGN_FAMILY_TOKENS = {
    "llama", "qwen", "gemma", "mistral", "mixtral", "phi", "deepseek", "yi",
    "falcon", "glm", "internlm", "baichuan", "olmo", "granite", "minicpm",
    "rwkv", "gemini", "claude", "kimi", "hunyuan", "ernie", "command",
    "nemotron", "hermes",
}


def resolve_org(*candidates: str) -> str:
    """First org_id resolvable from the given provider/prefix strings."""
    for candidate in candidates:
        if candidate and candidate.lower() in PROVIDER_TO_ORG:
            return PROVIDER_TO_ORG[candidate.lower()]
    return ""


def family_org(key: str) -> str:
    """Org the leading family token resolves to, else ""."""
    first = key.split("-")[0]
    return resolve_org(first, first.rstrip("0123456789"))


def mentions_org(key: str, org_id: str) -> bool:
    """True when any provider or family token of `org_id` occurs in the key."""
    return any(v == org_id and len(k) >= 3 and k in key
               for k, v in PROVIDER_TO_ORG.items())


def foreign_family(key: str, org_id: str) -> tuple:
    """(position, org) of the first family token owned by another lab, else
    (-1, "")."""
    for i, tok in enumerate(key.split("-")):
        base = tok.rstrip("0123456789")
        if base in FOREIGN_FAMILY_TOKENS:
            other = PROVIDER_TO_ORG.get(base, "")
            if other and other != org_id:
                return i, other
    return -1, ""
