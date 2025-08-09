from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import requests
import argparse
import time
from datetime import datetime
import os
import zipfile
import string
import random
import json
import tempfile
import logging
import re

class SportsbookBot:
    def __init__(self):
        # Initialize logger
        self.logger = logging.getLogger('SportsbookBot')
        self.logger.setLevel(logging.INFO)
        
        # Configurable verbosity for compact server logs
        self.verbose = os.getenv("BOT_VERBOSE", "0") == "1"
        # Create console handler
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.DEBUG if self.verbose else logging.INFO)
        # Compact formatter by default; more detailed if verbose
        formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s' if self.verbose else '%(message)s')
        console_handler.setFormatter(formatter)
        # Add handler to logger
        self.logger.addHandler(console_handler)
        
        try:
            self.logger.info("Starting bot")
            self.telegram_token = os.getenv("TELEGRAM_TOKEN", "7854981162:AAHoQ7VSqVR4VpFj_NmEMTq5pb9tFAlNcq0")
            self.chat_id = os.getenv("TELEGRAM_CHAT_ID", "-1002392441167")
            self.telegram_api_url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            
            # Test Telegram connection
            test_message = "🤖 Bot started"
            response = requests.post(
                self.telegram_api_url,
                json={
                    "chat_id": self.chat_id,
                    "text": test_message,
                    "parse_mode": "Markdown"
                }
            )
            if response.status_code == 200:
                if self.verbose:
                    self.logger.debug("Sent startup message to Telegram")
            else:
                self.logger.warning(f"Startup Telegram send failed: {response.text}")
                raise Exception(f"Telegram API error: {response.text}")
                
        except Exception as e:
            self.logger.error(f"Error initializing Telegram bot: {str(e)}")
            raise

        self.driver = None
        self.sent_bets = set()
        

    def _create_proxy_extension(self):
        """Create or update the Chrome proxy extension with current settings"""
        try:
            manifest_json = {
                "version": "1.0.0",
                "manifest_version": 2,
                "name": "Chrome Proxy Auth Extension",
                "permissions": [
                    "proxy",
                    "tabs",
                    "unlimitedStorage",
                    "storage",
                    "<all_urls>",
                    "webRequest",
                    "webRequestBlocking"
                ],
                "background": {
                    "scripts": ["background.js"]
                },
                "minimum_chrome_version": "22.0.0"
            }

            background_js = f"""
            var config = {{
                mode: "fixed_servers",
                rules: {{
                    singleProxy: {{
                        scheme: "http",
                        host: "{self.proxy['host']}",
                        port: {self.proxy['port']}
                    }},
                    bypassList: ["localhost"]
                }}
            }};

            chrome.proxy.settings.set({{value: config, scope: "regular"}}, function() {{}});

            function callbackFn(details) {{
                return {{
                    authCredentials: {{
                        username: "{self.proxy['username']}",
                        password: "{self.proxy['password']}"
                    }}
                }};
            }}

            chrome.webRequest.onAuthRequired.addListener(
                callbackFn,
                {{urls: ["<all_urls>"]}},
                ['blocking']
            );
            """

            # Write manifest and background files
            manifest_path = os.path.join(self.proxy_extension_dir, 'manifest.json')
            background_path = os.path.join(self.proxy_extension_dir, 'background.js')
            
            with open(manifest_path, 'w') as f:
                json.dump(manifest_json, f, indent=2)
            with open(background_path, 'w') as f:
                f.write(background_js)
                
            self.logger.info("Proxy extension created/updated successfully")
            return True
            
        except Exception as e:
            self.logger.error(f"Failed to create proxy extension: {str(e)}")
            return False

    def test_proxy_connection(self, max_retries=3):
        """Test the proxy connection with retries and comprehensive checks"""
        for attempt in range(max_retries):
            try:
                self.logger.info(f"Testing proxy connection (attempt {attempt + 1}/{max_retries})...")
                
                # Test direct connection first
                proxy_url = f"http://{self.proxy['username']}:{self.proxy['password']}@{self.proxy['host']}:{self.proxy['port']}"
                proxies = {
                    'http': proxy_url,
                    'https': proxy_url
                }
                
                # Test multiple IP check services
                test_urls = [
                    'http://ip-api.com/json',
                    'https://api.ipify.org?format=json',
                    'https://ipinfo.io/json'
                ]
                
                ip_results = []
                for url in test_urls:
                    try:
                        response = requests.get(url, proxies=proxies, timeout=10)
                        if response.status_code == 200:
                            data = response.json()
                            ip = data.get('query') or data.get('ip')
                            if ip:
                                ip_results.append(ip)
                                self.logger.info(f"IP from {url}: {ip}")
                    except Exception as e:
                        self.logger.warning(f"Failed to check IP from {url}: {str(e)}")
                
                if not ip_results:
                    raise Exception("Could not verify IP from any service")
                
                # Verify all IPs match
                if len(set(ip_results)) > 1:
                    self.logger.warning("IP addresses from different services don't match")
                    continue
                
                # Now test browser connection
                if not self.initialize_driver():
                    continue
                    
                try:
                    self.logger.info("Testing proxy connection in browser...")
                    # Use a more reliable IP check service
                    self.driver.get('https://api.ipify.org?format=json')
                    time.sleep(3)
                    
                    try:
                        # Parse JSON response directly from body
                        response_text = self.driver.find_element(By.TAG_NAME, "body").text
                        self.logger.error(f"Raw browser response body: {response_text}")
                        data = json.loads(response_text)
                        browser_ip = data.get('ip')
                        
                        if browser_ip:
                            self.logger.info(f"Browser IP: {browser_ip}")
                            
                            # Verify browser IP matches direct connection
                            if browser_ip in ip_results:
                                self.logger.info("✅ Proxy connection verified successfully")
                                self.logger.info(f"IP: {browser_ip}")
                                return True
                            else:
                                self.logger.warning("⚠️ Browser IP does not match direct connection")
                        else:
                            self.logger.error("Could not find IP in browser response")
                            
                    except Exception as e:
                        self.logger.error(f"Error parsing browser IP response: {str(e)}")
                        # Try alternative method
                        try:
                            self.driver.get('https://www.google.com/search?q=what+is+my+ip')
                            time.sleep(3)
                            ip_pattern = r'\b(?:\d{1,3}\.){3}\d{1,3}\b'
                            page_text = self.driver.find_element(By.TAG_NAME, "body").text
                            ip_matches = re.findall(ip_pattern, page_text)
                            
                            if ip_matches:
                                browser_ip = ip_matches[0]
                                self.logger.info(f"Browser IP (alternative method): {browser_ip}")
                                
                                if browser_ip in ip_results:
                                    self.logger.info("✅ Proxy connection verified successfully")
                                    self.logger.info(f"IP: {browser_ip}")
                                    return True
                                else:
                                    self.logger.warning("⚠️ Browser IP does not match direct connection")
                            else:
                                self.logger.error("Could not find IP address in browser")
                        except Exception as e2:
                            self.logger.error(f"Alternative IP check failed: {str(e2)}")
                        
                except Exception as e:
                    self.logger.error(f"Browser proxy test failed: {str(e)}")
                finally:
                    if hasattr(self, 'driver'):
                        self.driver.quit()
                        self.driver = None
                
            except Exception as e:
                self.logger.error(f"Proxy test attempt {attempt + 1} failed: {str(e)}")
                if attempt < max_retries - 1:
                    time.sleep(5)  # Wait before retry
                    continue
                
        self.logger.error("All proxy connection attempts failed")
        return False

    def initialize_driver(self):
        """Initialize Chrome driver with improved proxy and anti-detection settings"""
        try:
            chrome_options = Options()
            
            # Basic Chrome options
            chrome_options.add_argument('--no-sandbox')
            chrome_options.add_argument('--disable-dev-shm-usage')
            chrome_options.add_argument('--disable-gpu')
            chrome_options.add_argument('--disable-infobars')
            chrome_options.add_argument('--ignore-certificate-errors')
            chrome_options.add_argument('--ignore-ssl-errors')
            # Headless by default for server hosting
            if os.getenv("BOT_HEADLESS", "1") == "1":
                chrome_options.add_argument('--headless=new')
            
            # Anti-detection measures
            chrome_options.add_argument('--disable-blink-features=AutomationControlled')
            chrome_options.add_experimental_option('excludeSwitches', ['enable-automation'])
            chrome_options.add_experimental_option('useAutomationExtension', False)
            
            # Additional stability settings
            chrome_options.add_argument('--disable-web-security')
            chrome_options.add_argument('--allow-running-insecure-content')
            chrome_options.add_argument('--disable-features=IsolateOrigins,site-per-process')
            chrome_options.add_argument('--disable-site-isolation-trials')
            
            # Set window size
            chrome_options.add_argument('--window-size=1920,1080')
            
            # Initialize the driver with retry logic
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    service = Service(ChromeDriverManager().install())
                    self.driver = webdriver.Chrome(service=service, options=chrome_options)
                    self.driver.set_page_load_timeout(30)
                    
                    return True
                except Exception as e:
                    self.logger.error(f"Chrome initialization attempt {attempt + 1} failed: {str(e)}")
                    if attempt < max_retries - 1:
                        time.sleep(5)
                        continue
                    raise
                    
        except Exception as e:
            self.logger.error(f"Failed to initialize Chrome: {str(e)}")
            if hasattr(self, 'driver'):
                self.driver.quit()
                self.driver = None
            return False

    def solve_recaptcha(self):
        try:
            # Wait for page to fully load with extended timeout
            WebDriverWait(self.driver, 45).until(
                EC.presence_of_element_located((By.TAG_NAME, 'body'))
            )

            # Enhanced CAPTCHA detection with multiple indicators
            captcha_indicators = [
                'recaptcha',
                'captcha',
                'challenge',
                'verify-you-are-human'
            ]
            
            # Check if CAPTCHA is actually present
            page_source = self.driver.page_source.lower()
            if not any(indicator in page_source for indicator in captcha_indicators):
                print("No CAPTCHA detected on page")
                return True

            # Try solving methods with better error handling
            methods = [
                self._solve_audio_captcha,
                self._solve_visual_captcha,
                self._solve_with_manual_intervention
            ]

            for method in methods:
                try:
                    print(f"Attempting CAPTCHA solving method: {method.__name__}")
                    if method():
                        print("CAPTCHA solved successfully!")
                        return True
                except Exception as e:
                    print(f"Method {method.__name__} failed: {str(e)[:200]}")
                    self.driver.save_screenshot(
                        f"c:\\Users\\madcracker\\Desktop\\PPH bot\\captcha_failure_{method.__name__}.png"
                    )
                    continue

            return False

        except Exception as e:
            print(f"CAPTCHA solving process failed: {str(e)[:200]}")
            self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\captcha_fatal_error.png")
            return False

    def _solve_audio_captcha(self):
        try:
            iframes = self.driver.find_elements(By.TAG_NAME, 'iframe')
            for iframe in iframes:
                src = iframe.get_attribute('src') or ''
                if 'recaptcha' in src.lower():
                    try:
                        self.driver.switch_to.frame(iframe)
                        
                        # Enhanced audio button detection with multiple selectors
                        audio_selectors = [
                            (By.ID, 'recaptcha-audio-button'),
                            (By.CSS_SELECTOR, 'button[title*="audio" i]'),
                            (By.XPATH, '//button[contains(translate(., "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"), "audio")]')
                        ]
                        
                        audio_btn = None
                        for selector in audio_selectors:
                            try:
                                audio_btn = WebDriverWait(self.driver, 5).until(
                                    EC.element_to_be_clickable(selector)
                                )
                                break
                            except:
                                continue
                                
                        if not audio_btn:
                            raise Exception("Could not find audio challenge button")
                            
                        # More reliable clicking with multiple attempts
                        for _ in range(3):
                            try:
                                self.driver.execute_script("arguments[0].scrollIntoView();", audio_btn)
                                audio_btn.click()
                                time.sleep(2)
                                break
                            except:
                                self.driver.execute_script("arguments[0].click();", audio_btn)
                                time.sleep(2)
                                
                        # Get audio source with better error handling
                        audio_src = None
                        for _ in range(3):
                            try:
                                audio_src = WebDriverWait(self.driver, 5).until(
                                    lambda d: d.find_element(By.CSS_SELECTOR, 'audio#audio-source').get_attribute('src')
                                )
                                if audio_src:
                                    break
                            except:
                                time.sleep(2)
                                
                        if not audio_src:
                            raise Exception("Could not get audio source URL")
                            
                        print(f"Audio challenge URL: {audio_src}")
                        
                        # Manual input with better element handling
                        solution = input("Enter the audio challenge solution: ")
                        input_field = WebDriverWait(self.driver, 5).until(
                            EC.presence_of_element_located((By.ID, 'audio-response'))
                        )
                        input_field.clear()
                        input_field.send_keys(solution)
                        
                        verify_btn = WebDriverWait(self.driver, 5).until(
                            EC.element_to_be_clickable((By.ID, 'recaptcha-verify-button'))
                        )
                        verify_btn.click()
                        time.sleep(3)
                        
                        self.driver.switch_to.default_content()
                        return True
                        
                    except Exception as e:
                        print(f"Audio challenge failed: {str(e)[:200]}")
                        self.driver.switch_to.default_content()
                        continue
                        
            return False
            
        except Exception as e:
            print(f"Audio CAPTCHA solving error: {str(e)[:200]}")
            try:
                self.driver.switch_to.default_content()
            except:
                pass
            return False

    def _solve_with_manual_intervention(self):
        print("Manual CAPTCHA solving required")
        self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\manual_captcha.png")
        input("Please solve the CAPTCHA manually and press Enter to continue...")
        return True

    def _solve_visual_captcha(self):
        try:
            # Handle both reCAPTCHA v2 and v3 with additional attributes
            recaptcha_frames = self.driver.find_elements(By.XPATH,
                '//iframe[contains(@src, "recaptcha") or contains(@title, "recaptcha") or contains(@name, "recaptcha")]')
            
            for iframe in recaptcha_frames:
                try:
                    # Scroll into view with visual highlighting
                    self.driver.execute_script("""
                        arguments[0].scrollIntoView({block: 'center', behavior: 'smooth'});
                        arguments[0].style.border='4px solid #FF0000';
                        arguments[0].style.boxShadow='0 0 10px #FF0000';
                    """, iframe)
                    time.sleep(3)
                    
                    self.driver.switch_to.frame(iframe)
                    
                    # Handle checkbox with multiple verification methods
                    checkbox = WebDriverWait(self.driver, 15).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, '.recaptcha-checkbox'))
                    )
                    
                    # Visual feedback for checkbox
                    self.driver.execute_script("""
                        arguments[0].style.border='3px solid #00FF00';
                        arguments[0].style.boxShadow='0 0 10px #00FF00';
                    """, checkbox)
                    
                    # Multiple interaction attempts with different methods
                    for attempt in range(5):
                        try:
                            # Method 1: Direct click with offset
                            action = webdriver.ActionChains(self.driver)
                            action.move_to_element_with_offset(checkbox, 5, 5).click().perform()
                            time.sleep(5)
                            
                            # Method 2: JavaScript click with verification
                            self.driver.execute_script("arguments[0].click();", checkbox)
                            time.sleep(5)
                            
                            # Enhanced status verification
                            status = self.driver.execute_script("""
                                return arguments[0].getAttribute('aria-checked') === 'true' ||
                                       arguments[0].classList.contains('recaptcha-checkbox-checked');
                            """, checkbox)
                            
                            if status:
                                self.driver.switch_to.default_content()
                                self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\captcha_success.png")
                                return True
                                
                        except Exception as e:
                            print(f"CAPTCHA attempt {attempt + 1} failed: {str(e)[:100]}")
                            time.sleep(3)
                            continue
                            
                    self.driver.switch_to.default_content()
                    
                except Exception as e:
                    print(f"CAPTCHA frame handling failed: {str(e)[:100]}")
                    self.driver.switch_to.default_content()
                    continue
                    
            return False
            
        except Exception as e:
            print(f"Visual CAPTCHA solving error: {str(e)[:100]}")
            return False

        except Exception as e:
            print(f"CAPTCHA solving error: {str(e)[:100]}")
            self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\captcha_error.png")
            return False

    def is_logged_in(self):
        try:
            if not self.driver:
                return False
            
            # Check if we're on the sports page
            current_url = self.driver.current_url.lower()
            if "sports.html" in current_url:
                print("On sports page - logged in")
                return True
            
            # Check for balance indicator which is only visible when logged in
            try:
                balance_element = WebDriverWait(self.driver, 3).until(
                    EC.presence_of_element_located((By.XPATH, "//*[contains(text(), 'Balance $')]"))
                )
                print("Balance element found - logged in")
                return True
            except:
                pass
            
            # Check for other logged-in indicators
            indicators = [
                (By.XPATH, "//*[contains(text(), 'Sign Out')]"),
                (By.XPATH, "//*[contains(text(), 'Pending $')]"),
                (By.XPATH, "//*[contains(text(), 'Available $')]"),
                (By.XPATH, "//*[contains(text(), 'Free Play $')]")
            ]
            
            for locator in indicators:
                try:
                    element = WebDriverWait(self.driver, 3).until(
                        EC.visibility_of_element_located(locator)
                    )
                    print(f"Login success detected by: {locator}")
                    return True
                except:
                    continue
            
            # If we're not on login page but none of the indicators are found, try navigating to sports page
            if "login" not in current_url:
                try:
                    print("Attempting to navigate to sports page...")
                    self.driver.get("https://608bets.com/sports.html?v=1754699205154")
                    time.sleep(3)
                    if "sports.html" in self.driver.current_url.lower():
                        print("Successfully navigated to sports page - logged in")
                        return True
                except:
                    pass
            
            print("No login indicators found")
            return False
            
        except Exception as e:
            print(f"Login check error: {str(e)[:100]}")
            return False

    def login(self):
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                self.logger.info(f"Login attempt {attempt + 1}/{max_attempts}")
                if not self.initialize_driver():
                    print("Failed to initialize driver")
                    continue
                
                if self.verbose:
                    self.logger.debug("Navigating to website")
                self.driver.get("https://608bets.com")
                if self.verbose:
                    self.logger.debug(f"URL: {self.driver.current_url}")
                
                # Wait for page load and print page title
                WebDriverWait(self.driver, 10).until(
                    lambda d: d.execute_script('return document.readyState') == 'complete'
                )
                if self.verbose:
                    self.logger.debug(f"Title: {self.driver.title}")
                
                # Locate login form elements by provided absolute XPaths
                if self.verbose:
                    self.logger.debug("Locating login elements (XPaths)")
                username_xpath = "/html/body/div[1]/header/div[1]/div/div/div[1]/form/div[1]/input"
                password_xpath = "/html/body/div[1]/header/div[1]/div/div/div[1]/form/div[2]/input"
                submit_xpath = "/html/body/div[1]/header/div[1]/div/div/div[1]/form/div[3]/button"

                try:
                    username = WebDriverWait(self.driver, 10).until(
                        EC.presence_of_element_located((By.XPATH, username_xpath))
                    )
                    password = WebDriverWait(self.driver, 10).until(
                        EC.presence_of_element_located((By.XPATH, password_xpath))
                    )
                    submit = WebDriverWait(self.driver, 10).until(
                        EC.element_to_be_clickable((By.XPATH, submit_xpath))
                    )
                except Exception:
                    print("Could not find one or more login form elements via provided XPaths")
                    self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\login_form_not_found.png")
                    continue
                
                # Fill credentials (env overrides for server hosting)
                if self.verbose:
                    self.logger.debug("Filling credentials")
                username.clear()
                username.send_keys(os.getenv("SPORTSBOOK_USERNAME", "Dve712"))
                password.clear()
                password.send_keys(os.getenv("SPORTSBOOK_PASSWORD", "AZ12345"))
                if self.verbose:
                    self.logger.debug("Submitting login form")
                submit.click()
                if self.verbose:
                    self.logger.debug("Login submitted")
                
                # Wait for login to complete
                time.sleep(5)
                if self.is_logged_in():
                    self.logger.info("Logged in")
                    try:
                        # Navigate to sports page after successful login
                        self.driver.get("https://608bets.com/sports.html?v=1754699205154")
                        time.sleep(3)
                    except Exception:
                        pass
                    return True
                
                # Additional check for error messages
                try:
                    error_msg = self.driver.find_element(By.CLASS_NAME, "error-message").text
                    print(f"Login error: {error_msg}")
                except:
                    pass
                    
            except Exception as e:
                print(f"Login attempt {attempt + 1} failed: {str(e)[:100]}")
                if self.driver:
                    self.driver.save_screenshot(f"c:\\Users\\madcracker\\Desktop\\PPH bot\\login_error_{attempt}.png")
                continue
                
        return False

    def refresh_pending_bets(self):
        """Click Refresh, wait 10s, then go back to Pending bets list."""
        try:
            sports_url = "https://608bets.com/sports.html?v=1754699205154"
            refresh_xpath = "/html/body/div[1]/div/section[2]/div[1]/div[6]"
            pending_xpath = "/html/body/div[1]/div/header/div[2]/div[2]/div[2]"
            session_expired_xpath = "/html/body/div/button"

            # If session expired modal/button is present, signal caller to re-login
            try:
                expired_btn = WebDriverWait(self.driver, 2).until(
                    EC.visibility_of_element_located((By.XPATH, session_expired_xpath))
                )
                self.logger.warning("Session expired detected before refresh.")
                try:
                    expired_btn.click()
                except Exception:
                    self.driver.execute_script("arguments[0].click();", expired_btn)
                return False
            except Exception:
                pass

            # Ensure we are on sports page
            try:
                if "sports.html" not in (self.driver.current_url or "").lower():
                    self.driver.get(sports_url)
                    WebDriverWait(self.driver, 10).until(
                        lambda d: "sports.html" in d.current_url.lower()
                    )
            except Exception:
                self.driver.get(sports_url)

            # Click Refresh
            refresh_btn = WebDriverWait(self.driver, 15).until(
                EC.element_to_be_clickable((By.XPATH, refresh_xpath))
            )
            self.driver.execute_script("arguments[0].scrollIntoView(true);", refresh_btn)
            time.sleep(0.5)
            try:
                refresh_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", refresh_btn)
            self.logger.info("Clicked refresh bets; waiting 10s for data to update...")
            time.sleep(10)

            # Re-open Pending after refresh
            pending_bets_btn = WebDriverWait(self.driver, 20).until(
                EC.element_to_be_clickable((By.XPATH, pending_xpath))
            )
            self.driver.execute_script("arguments[0].scrollIntoView(true);", pending_bets_btn)
            time.sleep(0.5)
            try:
                pending_bets_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", pending_bets_btn)
            return True

        except Exception as e:
            self.logger.error(f"Failed to refresh and open pending bets: {e}")
            return False

    def check_new_bets(self):
        try:
            if self.verbose:
                self.logger.debug("Checking pending bets")
            
            # Use provided XPaths
            pending_xpath = "/html/body/div[1]/div/header/div[2]/div[2]/div[2]"
            first_bet_header_xpath = "/html/body/div[1]/div/section[2]/div[2]/div[5]/div[2]/div/div/div[2]/table/tbody/tr[1]/td[2]/div[1]"
            session_expired_xpath = "/html/body/div/button"
            show_ticket_input_xpath = "/html/body/div[1]/div/section[2]/div[2]/div[5]/div[2]/div/div/div[2]/table/thead/tr/th[2]/div/div/input"
            first_ticket_number_xpath = "/html/body/div[1]/div/section[2]/div[2]/div[5]/div[2]/div/div/div[2]/table/tbody/tr[1]/td[1]/div/span"

            # If session expired modal/button is present, let caller recover (re-login)
            try:
                expired_btn = WebDriverWait(self.driver, 2).until(
                    EC.visibility_of_element_located((By.XPATH, session_expired_xpath))
                )
                self.logger.warning("Session expired detected while checking bets.")
                try:
                    expired_btn.click()
                except Exception:
                    self.driver.execute_script("arguments[0].click();", expired_btn)
                return False
            except Exception:
                pass

            # Click Pending
            pending_bets_btn = WebDriverWait(self.driver, 20).until(
                EC.element_to_be_clickable((By.XPATH, pending_xpath))
            )
            self.driver.execute_script("arguments[0].scrollIntoView(true);", pending_bets_btn)
            time.sleep(1)
            try:
                pending_bets_btn.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", pending_bets_btn)
            if self.verbose:
                self.logger.debug("Opened Pending")
            time.sleep(2)

            # Do NOT refresh here per instruction. If refresh is ever clicked elsewhere
            # and causes navigation away, we re-open Pending below by checking for rows.

            # Ensure first bet is present and expand it to reveal details structure
            try:
                first_bet_header = WebDriverWait(self.driver, 20).until(
                    EC.element_to_be_clickable((By.XPATH, first_bet_header_xpath))
                )
            except Exception:
                # If first bet header is not found, try clicking Pending again (e.g., after an accidental refresh)
                try:
                    pending_bets_btn = WebDriverWait(self.driver, 10).until(
                        EC.element_to_be_clickable((By.XPATH, pending_xpath))
                    )
                    self.driver.execute_script("arguments[0].scrollIntoView(true);", pending_bets_btn)
                    time.sleep(0.5)
                    try:
                        pending_bets_btn.click()
                    except Exception:
                        self.driver.execute_script("arguments[0].click();", pending_bets_btn)
                    first_bet_header = WebDriverWait(self.driver, 15).until(
                        EC.element_to_be_clickable((By.XPATH, first_bet_header_xpath))
                    )
                except Exception:
                    print("Could not locate first bet after opening Pending")
                    return False

            self.driver.execute_script("arguments[0].scrollIntoView(true);", first_bet_header)
            time.sleep(0.5)
            try:
                first_bet_header.click()
            except Exception:
                self.driver.execute_script("arguments[0].click();", first_bet_header)
            if self.verbose:
                self.logger.debug("Expanded first bet")
            time.sleep(1.5)
            
            # After sending all bets, use "show ticket number" control for faster cross-checks.
            # If present, it will show ticket numbers in the first column for quick dedupe.
            try:
                show_ticket_input = WebDriverWait(self.driver, 5).until(
                    EC.presence_of_element_located((By.XPATH, show_ticket_input_xpath))
                )
                # If it's a checkbox or input, attempt to click/toggle
                try:
                    self.driver.execute_script("arguments[0].scrollIntoView(true);", show_ticket_input)
                    time.sleep(0.2)
                    show_ticket_input.click()
                except Exception:
                    self.driver.execute_script("arguments[0].click();", show_ticket_input)
                # Wait for first ticket number to show
                WebDriverWait(self.driver, 5).until(
                    EC.visibility_of_element_located((By.XPATH, first_ticket_number_xpath))
                )
            except Exception:
                # Not critical if this control is absent; continue normally
                pass

            # Get all bet rows
            bet_rows = self.driver.find_elements(By.XPATH, "/html/body/div[1]/div/section[2]/div[2]/div[5]/div[2]/div/div/div[2]/table/tbody/tr")
            self.logger.info(f"Pending: {len(bet_rows)}")
            
            for row_index in range(1, len(bet_rows) + 1):
                try:
                    base_row_xpath = f"/html/body/div[1]/div/section[2]/div[2]/div[5]/div[2]/div/div/div[2]/table/tbody/tr[{row_index}]"
                    row_header_xpath = f"{base_row_xpath}/td[2]/div[1]"

                    # Expand this bet's details
                    header_el = WebDriverWait(self.driver, 10).until(
                        EC.element_to_be_clickable((By.XPATH, row_header_xpath))
                    )
                    # Capture pick text from the row header to show which line is selected
                    pick_text = (header_el.text or "").strip() or "N/A"
                    self.driver.execute_script("arguments[0].scrollIntoView(true);", header_el)
                    time.sleep(0.3)
                    try:
                        header_el.click()
                    except Exception:
                        self.driver.execute_script("arguments[0].click();", header_el)
                    time.sleep(0.6)

                    # Field XPaths based on provided structure
                    x_ticket = f"{base_row_xpath}/td[2]/div[2]/div/div[1]/div[2]/strong"
                    x_status = f"{base_row_xpath}/td[2]/div[2]/div/div[2]/div[2]"
                    x_riskwin = f"{base_row_xpath}/td[2]/div[2]/div/div[3]/div[2]"
                    x_game = f"{base_row_xpath}/td[2]/div[2]/div/div[5]/div[2]"
                    x_selection = f"{base_row_xpath}/td[2]/div[2]/div/div[6]/div[2]"
                    x_sched = f"{base_row_xpath}/td[2]/div[2]/div/div[7]/div[2]"
                    x_acc = f"{base_row_xpath}/td[2]/div[2]/div/div[8]/div[2]"
                    x_placed = f"{base_row_xpath}/td[2]/div[2]/div/div[9]/div[2]"
                    x_note = f"{base_row_xpath}/td[2]/div[2]/div/div[10]/div[2]"
                    x_ticket_cell = f"{base_row_xpath}/td[1]/div/span"

                    def get_text_or_na(xpath: str) -> str:
                        try:
                            el = WebDriverWait(self.driver, 3).until(
                                EC.presence_of_element_located((By.XPATH, xpath))
                            )
                            return el.text.strip() or "N/A"
                        except Exception:
                            return "N/A"

                    # Read ticket id; fallback to first column ticket number if details block not populated
                    ticket_id = get_text_or_na(x_ticket)
                    if ticket_id == "N/A":
                        # Try clicking the expand cell (left caret) then read again
                        try:
                            expand_cell = WebDriverWait(self.driver, 2).until(
                                EC.element_to_be_clickable((By.XPATH, f"{base_row_xpath}/td[1]"))
                            )
                            try:
                                expand_cell.click()
                            except Exception:
                                self.driver.execute_script("arguments[0].click();", expand_cell)
                            time.sleep(0.5)
                        except Exception:
                            pass
                        # Fallback read from first column cell
                        ticket_id = get_text_or_na(x_ticket_cell)
                    status_text = get_text_or_na(x_status)
                    risk_win_text = get_text_or_na(x_riskwin)
                    game_text = get_text_or_na(x_game)
                    selection_text = get_text_or_na(x_selection)
                    scheduled_time = get_text_or_na(x_sched)
                    accepted_time = get_text_or_na(x_acc)
                    placed_time = get_text_or_na(x_placed)
                    note_text = get_text_or_na(x_note)

                    # Parse Risk/Win "A / B"
                    risk_text = "N/A"
                    win_text = "N/A"
                    if "/" in risk_win_text:
                        parts = [p.strip() for p in risk_win_text.split("/")]
                        if len(parts) >= 2:
                            risk_text, win_text = parts[0], parts[1]

                    if not ticket_id or ticket_id == "N/A":
                        if self.verbose:
                            self.logger.debug(f"Row {row_index}: empty ticket id; skipped")
                        continue
                        
                    if ticket_id in self.sent_bets:
                        if self.verbose:
                            self.logger.debug(f"Already sent: {ticket_id}")
                        continue
                        
                    if "pending" in status_text.lower():
                        bet_details = (
                            f"📌 *NEW BET PLACED* 📌\n"
                            f"━━━━━━━━━━━━━━━━━━\n"
                            f"🎫 *Ticket Details*\n"
                            f"• ID: `{ticket_id}`\n"
                            f"• Status: {status_text}\n\n"
                            f"🎮 *Bet Information*\n"
                            f"• Pick: {pick_text}\n"
                            f"• Game: {game_text}\n"
                            f"• Selection: {selection_text}\n"
                            f"• Note: {note_text}\n\n"
                            f"💰 *Wager Details*\n"
                            f"• Risk: {risk_text}\n"
                            f"• To Win: {win_text}\n\n"
                            f"⏰ *Timing Information*\n"
                            f"• Scheduled: {scheduled_time}\n"
                            f"• Accepted: {accepted_time}\n"
                            f"• Placed: {placed_time}\n\n"
                            f"━━━━━━━━━━━━━━━━━━\n"
                            f"✅ *Status*: {status_text}"
                        )

                        try:
                            success, result = self.send_telegram_message(bet_details)
                            if success:
                                self.logger.info(f"Sent: {ticket_id}")
                                self.sent_bets.add(ticket_id)
                            else:
                                self.logger.warning(f"Telegram send failed for {ticket_id}: {result}")
                                self.send_telegram_message(
                                    f"⚠️ Error sending detailed bet notification for ticket {ticket_id}. Please check the bot logs."
                                )
                        except Exception as e:
                            self.logger.error(f"Telegram send exception for {ticket_id}: {e}")
                            try:
                                self.send_telegram_message(
                                    f"⚠️ Error sending detailed bet notification for ticket {ticket_id}. Please check the bot logs."
                                )
                            except Exception:
                                pass

                    # Collapse this bet back (optional)
                    try:
                        header_el.click()
                        time.sleep(0.2)
                    except Exception:
                        pass
                        
                except Exception as e:
                    print(f"Error processing bet row {row_index}: {e}")
                    continue
            
            return True
            
        except Exception as e:
            self.logger.error(f"Check bets error: {e}")
            self.driver.save_screenshot("c:\\Users\\madcracker\\Desktop\\PPH bot\\check_bets_error.png")
            return False

    def send_telegram_message(self, text, max_retries=3):
        for retry in range(max_retries):
            try:
                response = requests.post(
                    self.telegram_api_url,
                    json={
                        "chat_id": self.chat_id,
                        "text": text,
                        "parse_mode": "Markdown",
                        "disable_web_page_preview": True
                    }
                )
                if response.status_code == 200:
                    return True, response.json()
                else:
                    if self.verbose:
                        self.logger.debug(f"Telegram API error ({retry + 1}): {response.text}")
                    if retry < max_retries - 1:
                        time.sleep(2)
                        continue
                    return False, response.text
            except Exception as e:
                if self.verbose:
                    self.logger.debug(f"Telegram send exception ({retry + 1}): {str(e)}")
                if retry < max_retries - 1:
                    time.sleep(2)
                    continue
                return False, str(e)
        return False, "Max retries exceeded"

    def run(self):
        try:
            while True:
                try:
                    # Ensure session is valid; only login when truly needed
                    if not self.is_logged_in():
                        if not self.login():
                            time.sleep(5)
                            continue
                    
                    # Refresh to load new bets, then open Pending and check
                    if not self.refresh_pending_bets():
                        # If refresh failed, attempt to recover by re-login on next loop
                        time.sleep(5)
                        continue

                    if not self.check_new_bets():
                        # If checking failed, it may be a session issue; try relogging next loop
                        time.sleep(5)
                        continue
                    
                    # Loop continues; refresh_pending_bets handles the 10s wait
                        
                except Exception as e:
                    self.logger.error(f"Runtime error: {e}")
                    try:
                        if self.driver:
                            self.driver.quit()
                    except:
                        pass
                    # Attempt to re-login on next iteration
                    self.initialize_driver()
                    continue
                    
        except KeyboardInterrupt:
            print("Shutting down bot...")
        finally:
            try:
                if self.driver:
                    self.driver.quit()
            except:
                pass

    def run_once(self) -> bool:
        """Run a single refresh + pending check cycle for shell/cron usage."""
        try:
            if not self.is_logged_in():
                if not self.login():
                    return False
            if not self.refresh_pending_bets():
                return False
            return self.check_new_bets()
        finally:
            try:
                if self.driver:
                    self.driver.quit()
            except Exception:
                pass

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sportsbook bot runner")
    parser.add_argument("mode", nargs="?", default="loop", choices=["loop", "once"], help="Run mode: loop (default) or once")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    parser.add_argument("--no-headless", action="store_true", help="Disable headless mode")
    args = parser.parse_args()

    # Apply CLI flags via env knobs used inside the bot
    if args.verbose:
        os.environ["BOT_VERBOSE"] = "1"
    if args.no_headless:
        os.environ["BOT_HEADLESS"] = "0"

    bot = SportsbookBot()
    if args.mode == "once":
        ok = bot.run_once()
        raise SystemExit(0 if ok else 1)
    else:
        bot.run()