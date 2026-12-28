import asyncio
import json
import os
import random
from datetime import datetime
import aiohttp
from faker import Faker
from playwright.async_api import async_playwright

# --- Configuration ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROXY_FILE = os.path.join(BASE_DIR, "working_proxies.txt")
LOGS_FILE = os.path.join(BASE_DIR, "automation_logs.json")
DELAY_MIN = 5   # Minimum seconds between actions
DELAY_MAX = 15  # Maximum seconds between actions

fake = Faker()

DEVICE_PROFILES = [
    {
        "os": "Windows",
        "platform": "Win32",
        "arch": "x86",
        "bitness": "64",
        "model": "",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "viewport": {"width": 1920, "height": 1080},
        "timezone_id": "America/New_York",
        "locale": "en-US",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "gpu_vendor": "Google Inc. (NVIDIA)",
        "gpu_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0)",
    },
    {
        "os": "macOS",
        "platform": "MacIntel",
        "arch": "arm",
        "bitness": "64",
        "model": "",
        "user_agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4_1) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "viewport": {"width": 1440, "height": 900},
        "timezone_id": "America/Los_Angeles",
        "locale": "en-US",
        "hardware_concurrency": 10,
        "device_memory": 16,
        "gpu_vendor": "Apple Inc.",
        "gpu_renderer": "Apple M2",
    },
    {
        "os": "Linux",
        "platform": "Linux x86_64",
        "arch": "x86",
        "bitness": "64",
        "model": "",
        "user_agent": (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"
        ),
        "viewport": {"width": 1366, "height": 768},
        "timezone_id": "Europe/London",
        "locale": "en-GB",
        "hardware_concurrency": 4,
        "device_memory": 8,
        "gpu_vendor": "Google Inc. (Intel)",
        "gpu_renderer": "ANGLE (Intel, Mesa Intel(R) UHD Graphics 630)",
    },
]


def build_stealth_init_script(profile: dict) -> str:
    """Inject WebRTC leak protection and client-hint / navigator overrides."""
    payload = json.dumps(profile)
    return f"""
    (() => {{
        const fp = {payload};

        // 1. WebRTC Leak Protection
        const blockRTC = () => {{
            throw new DOMException("WebRTC disabled by privacy policy", "NotSupportedError");
        }};
        if (window.RTCPeerConnection) {{
            window.RTCPeerConnection = blockRTC;
        }}
        if (window.webkitRTCPeerConnection) {{
            window.webkitRTCPeerConnection = blockRTC;
        }}
        if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia) {{
            navigator.mediaDevices.getUserMedia = async () => {{
                throw new DOMException("Media access blocked", "NotAllowedError");
            }};
        }}

        // 2. Navigator overrides
        const defineProp = (obj, prop, value) => {{
            try {{
                Object.defineProperty(obj, prop, {{
                    get: () => value,
                    configurable: true
                }});
            }} catch (_) {{}}
        }};

        defineProp(navigator, "platform", fp.platform);
        defineProp(navigator, "hardwareConcurrency", fp.hardware_concurrency);
        defineProp(navigator, "deviceMemory", fp.device_memory);
        defineProp(navigator, "language", fp.locale);
        defineProp(navigator, "languages", [fp.locale, fp.locale.split("-")[0]]);

        // 3. User-Agent Client Hints
        if (navigator.userAgentData) {{
            const brands = [
                {{ brand: "Chromium", version: "124" }},
                {{ brand: "Google Chrome", version: "124" }},
                {{ brand: "Not-A.Brand", version: "99" }},
            ];
            defineProp(navigator.userAgentData, "brands", brands);
            defineProp(navigator.userAgentData, "mobile", false);
            defineProp(navigator.userAgentData, "platform", fp.os);
            navigator.userAgentData.getHighEntropyValues = async () => ({{
                architecture: fp.arch,
                bitness: fp.bitness,
                model: fp.model,
                platform: fp.os,
                platformVersion: "15.0.0",
                uaFullVersion: "124.0.6367.91",
            }});
        }}

        // 4. WebGL vendor/renderer spoofing
        const origGetParameter = WebGLRenderingContext.prototype.getParameter;
        WebGLRenderingContext.prototype.getParameter = function(parameter) {{
            if (parameter === 37445) return fp.gpu_vendor;
            if (parameter === 37446) return fp.gpu_renderer;
            return origGetParameter.call(this, parameter);
        }};
    }})();
    """


class AdsterraBot:
    def __init__(self):
        self.working_proxies = []
        self.profiles_created = 0
        self.failed_proxies = 0

    def _format_proxy_url(self, proxy: str) -> str:
        proxy = proxy.strip()
        if proxy.startswith(("http://", "https://", "socks5://")):
            return proxy
        return f"http://{proxy}"

    async def verify_proxy(self, proxy):
        """Check if a proxy is alive and returns a valid IP."""
        try:
            proxy_url = self._format_proxy_url(proxy)
            url = "http://ip-api.com/json?fields=status,message,country,city"
            headers = {"User-Agent": "Mozilla/5.0"}

            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(url, proxy=proxy_url, headers=headers) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get("status") == "success":
                            print(f"[+] Proxy {proxy} is WORKING! Country: {data.get('country')}")
                            return True
            return False
        except Exception:
            return False

    async def load_and_verify_proxies(self, proxy_list=None):
        """Load proxies from user input or file, then verify them."""
        print("Starting Proxy Verification...")

        if not proxy_list:
            if os.path.exists(PROXY_FILE):
                with open(PROXY_FILE, "r", encoding="utf-8") as f:
                    proxy_list = [line.strip() for line in f if line.strip()]
            else:
                proxy_list = []

        if not proxy_list:
            self.working_proxies = []
            return

        tasks = [self.verify_proxy(p) for p in proxy_list]
        results = await asyncio.gather(*tasks)

        self.working_proxies = [p for p, res in zip(proxy_list, results) if res]
        print(f"Found {len(self.working_proxies)} Working Proxies out of {len(proxy_list)}")

        with open(PROXY_FILE, "w", encoding="utf-8") as f:
            for p in self.working_proxies:
                f.write(f"{p}\n")

    def generate_profile_data(self):
        """Generate realistic dummy data for the profile."""
        return {
            "name": fake.name(),
            "username": fake.user_name(),
            "email": fake.email(),
            "phone": f"+1{random.randint(2000000000, 9999999999)}",
            "address": fake.address().replace("\n", ", "),
            "bio": fake.paragraph(nb_sentences=3),
            "tags": ["Test", "User", "Demo"],
            "role": random.choice(["User", "Editor", "Viewer"]),
            "status": "Active",
        }

    async def create_profile_in_browser(self, page, proxy, profile_data):
        """Simulate creating a profile on the target website."""
        try:
            await page.goto("https://your-target-site.com/create-profile", timeout=60000)

            await page.fill('input[name="Name"]', profile_data["name"])
            await page.fill('input[name="Username"]', profile_data["username"])
            await page.fill('input[name="Email"]', profile_data["email"])
            await page.fill('textarea[name="Bio"]', profile_data["bio"])
            await page.select_option('select[name="Role"]', profile_data["role"])

            await page.click('button:text("Create Profile")')
            await page.wait_for_selector(".success-message, .profile-id", timeout=10000)

            self.profiles_created += 1
            log_action("CREATE", profile_data["username"], proxy, "Success")
            print(f"[+] Profile Created: {profile_data['username']} via {proxy}")

            await self.edit_profile(page, profile_data)
            return True
        except Exception as e:
            log_action("FAIL", profile_data.get("username", "Unknown"), proxy, str(e))
            return False

    async def edit_profile(self, page, profile_data):
        """Simulate editing the profile just created."""
        try:
            await page.goto("https://your-target-site.com/edit-profile", timeout=30000)
            await asyncio.sleep(random.uniform(2, 5))

            new_bio = f"Edited bio for {profile_data['name']}. Added some activity."
            await page.fill('textarea[name="Bio"]', new_bio)
            await page.click('button:text("Update Profile")')

            await page.wait_for_selector(".notification-toast", timeout=5000)
            log_action("EDIT", profile_data["username"], None, "Success")
        except Exception:
            pass

    async def open_tab_with_fingerprint(self, browser, proxy, index):
        """Open a separate context + page with init scripts for fingerprint & WebRTC guard."""
        fp = random.choice(DEVICE_PROFILES)
        init_script = build_stealth_init_script(fp)

        context = await browser.new_context(
            proxy={"server": self._format_proxy_url(proxy)},
            user_agent=fp["user_agent"],
            viewport=fp["viewport"],
            screen=fp["viewport"],
            timezone_id=fp["timezone_id"],
            locale=fp["locale"],
            extra_http_headers={
                "Sec-CH-UA-Platform": f'"{fp["os"]}"',
                "Sec-CH-UA-Arch": f'"{fp["arch"]}"',
            },
        )
        await context.add_init_script(init_script)

        page = await context.new_page()
        await page.add_init_script(init_script)

        print(
            f"[Tab #{index}] {fp['os']} | arch={fp['arch']} | "
            f"res={fp['viewport']['width']}x{fp['viewport']['height']} | tz={fp['timezone_id']}"
        )
        return context, page

    async def run_automation(self, proxy_list=None):
        """Main loop to process all proxies with isolated per-tab fingerprints."""
        await self.load_and_verify_proxies(proxy_list)

        if not self.working_proxies:
            print("No working proxies found. Exiting.")
            return

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--enforce-webrtc-ip-permission-check",
                ],
            )

            for idx, proxy in enumerate(self.working_proxies, start=1):
                print(f"\nProcessing Proxy: {proxy}")
                context, page = await self.open_tab_with_fingerprint(browser, proxy, idx)

                profile_data = self.generate_profile_data()
                success = await self.create_profile_in_browser(page, proxy, profile_data)

                if not success:
                    self.failed_proxies += 1

                await context.close()

                delay = random.uniform(DELAY_MIN, DELAY_MAX)
                print(f"Waiting {delay:.2f} seconds before next profile...")
                await asyncio.sleep(delay)

            await browser.close()
            print(
                f"\nAutomation Complete. Profiles Created: {self.profiles_created}, "
                f"Failed: {self.failed_proxies}"
            )


def log_action(action, username, proxy, status):
    """Save logs to JSON file."""
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "action": action,
        "username": username,
        "proxy": proxy,
        "status": status,
    }

    logs = []
    if os.path.exists(LOGS_FILE):
        with open(LOGS_FILE, "r", encoding="utf-8") as f:
            try:
                logs = json.load(f)
            except json.JSONDecodeError:
                logs = []

    logs.append(log_entry)

    with open(LOGS_FILE, "w", encoding="utf-8") as f:
        json.dump(logs, f, indent=4)


if __name__ == "__main__":
    bot = AdsterraBot()
    asyncio.run(bot.run_automation())
