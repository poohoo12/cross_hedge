#!/usr/bin/env python3
"""
🔀 크로스 헤지 봇 v1.0 (Ostium × Extended 통합)

두 거래소 크로스 헤지 전략:
- Ostium (Arbitrum): 한쪽 방향 포지션
- Extended (StarkNet): 반대 방향 포지션

특징:
- 서로 다른 거래소에서 헤지 → 거래소 리스크 분산
- 양쪽 OI 파밍 리워드 동시 획득
- 가격 괴리 모니터링
- 합산 PnL 관리
- 텔레그램 알림 지원
"""

import tkinter as tk
from tkinter import scrolledtext, messagebox, ttk
import asyncio
import threading
from decimal import Decimal, ROUND_DOWN
from datetime import datetime
from typing import Optional, Dict, Tuple
import time
import httpx

# ============================================
# SDK 임포트
# ============================================

# Ostium SDK
try:
    from ostium_python_sdk import OstiumSDK
    from ostium_python_sdk.config import NetworkConfig as OstiumNetworkConfig
    from eth_account import Account
    OSTIUM_SDK_AVAILABLE = True
    print("✅ Ostium SDK 로드 성공!")
except ImportError as e:
    OSTIUM_SDK_AVAILABLE = False
    print(f"❌ Ostium SDK 로드 실패: {e}")
    print("   pip install ostium-python-sdk")

# Extended SDK
try:
    from x10.perpetual.accounts import StarkPerpetualAccount
    from x10.perpetual.trading_client import PerpetualTradingClient
    from x10.perpetual.configuration import MAINNET_CONFIG as X10_MAINNET, TESTNET_CONFIG as X10_TESTNET
    from x10.perpetual.orders import OrderSide, TimeInForce
    from x10.perpetual.orderbook import OrderBook
    EXTENDED_SDK_AVAILABLE = True
    print("✅ Extended SDK 로드 성공!")
except ImportError as e:
    EXTENDED_SDK_AVAILABLE = False
    print(f"❌ Extended SDK 로드 실패: {e}")
    print("   pip install x10-python-trading-starknet")

# ============================================
# 🔧 설정 섹션
# ============================================

# ═══════════════════════════════════════════
# 📌 OSTIUM 설정 (Arbitrum)
# ═══════════════════════════════════════════
OSTIUM_PRIVATE_KEY = ""  # EVM 프라이빗 키 (0x...)

OSTIUM_RPC_URLS = [
    "https://arb-mainnet.g.alchemy.com/v2/YOUR_ALCHEMY_KEY",  # 1순위
    "https://arbitrum-one.public.blastapi.io",                 # 2순위
    "https://arb1.arbitrum.io/rpc",                            # 3순위
]

# ═══════════════════════════════════════════
# 📌 EXTENDED 설정 (StarkNet)
# ═══════════════════════════════════════════
EXTENDED_API_KEY = ""
EXTENDED_PUBLIC_KEY = ""
EXTENDED_PRIVATE_KEY = ""
EXTENDED_VAULT = 0

# ═══════════════════════════════════════════
# 📌 공통 설정
# ═══════════════════════════════════════════
USE_MAINNET = True  # True: 메인넷, False: 테스트넷

# 헤지 방향 설정
# "OSTIUM_LONG": Ostium 롱 + Extended 숏
# "OSTIUM_SHORT": Ostium 숏 + Extended 롱
HEDGE_DIRECTION = "OSTIUM_LONG"

# 텔레그램 알림 (선택사항)
TELEGRAM_BOT_TOKEN = ""  # @BotFather에서 발급
TELEGRAM_CHAT_ID = ""    # @userinfobot에서 확인

# ═══════════════════════════════════════════
# Ostium Pair Index 매핑
# ═══════════════════════════════════════════
OSTIUM_PAIRS = {
    "BTC": {"pair_index": 0, "extended_market": "BTC-USD"},
    "ETH": {"pair_index": 1, "extended_market": "ETH-USD"},
    "SOL": {"pair_index": 9, "extended_market": "SOL-USD"},
}


# ============================================
# 텔레그램 알림
# ============================================
async def send_telegram(message: str):
    """텔레그램 알림 전송"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        async with httpx.AsyncClient(timeout=10.0) as client:
            await client.post(url, json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML"
            })
    except Exception as e:
        print(f"텔레그램 전송 실패: {e}")


# ============================================
# Ostium 클라이언트
# ============================================
class OstiumClient:
    """Ostium DEX 클라이언트"""
    
    def __init__(self, callback=None):
        self.sdk: Optional[OstiumSDK] = None
        self.callback = callback
        self.public_address = ""
        self.current_rpc_index = 0
        
    def log(self, msg):
        if self.callback:
            self.callback(msg)
    
    async def init(self) -> bool:
        """초기화"""
        if not OSTIUM_SDK_AVAILABLE:
            self.log("[OSTIUM] ❌ SDK 미설치")
            return False
        
        if not OSTIUM_PRIVATE_KEY:
            self.log("[OSTIUM] ❌ 프라이빗 키 미설정")
            return False
        
        # 키 검증
        try:
            key = OSTIUM_PRIVATE_KEY.strip()
            if not key.startswith("0x"):
                key = "0x" + key
            account = Account.from_key(key)
            self.public_address = account.address
        except Exception as e:
            self.log(f"[OSTIUM] ❌ 키 오류: {e}")
            return False
        
        # RPC 연결
        for i, rpc_url in enumerate(OSTIUM_RPC_URLS):
            if not rpc_url or "YOUR_" in rpc_url:
                continue
            
            try:
                config = OstiumNetworkConfig.mainnet() if USE_MAINNET else OstiumNetworkConfig.testnet()
                self.sdk = OstiumSDK(config, key, rpc_url)
                self.current_rpc_index = i
                
                network = "메인넷" if USE_MAINNET else "테스트넷"
                self.log(f"[OSTIUM] ✅ {network} 연결 성공")
                self.log(f"[OSTIUM] 주소: {self.public_address[:10]}...{self.public_address[-6:]}")
                return True
                
            except Exception as e:
                self.log(f"[OSTIUM] RPC {i+1} 실패: {e}")
                continue
        
        self.log("[OSTIUM] ❌ 모든 RPC 연결 실패")
        return False
    
    async def get_price(self, asset: str = "BTC") -> Tuple[Decimal, Decimal]:
        """가격 조회 (bid, ask)"""
        try:
            # SDK 가격 조회
            if hasattr(self.sdk, 'price') and hasattr(self.sdk.price, 'get_price'):
                result = self.sdk.price.get_price(asset, "USD")
                if asyncio.iscoroutine(result):
                    result = await result
                
                if isinstance(result, tuple):
                    price = Decimal(str(result[0]))
                else:
                    price = Decimal(str(result))
                
                if price > 0:
                    spread = price * Decimal("0.001")  # 0.1% 스프레드
                    return price - spread, price + spread
            
            # REST API 백업
            async with httpx.AsyncClient(timeout=5.0) as client:
                url = f"https://metadata-backend.ostium.io/PricePublish/latest-price?asset={asset}USD"
                response = await client.get(url)
                if response.status_code == 200:
                    data = response.json()
                    price = Decimal(str(data.get('price', 0)))
                    if price > 0:
                        spread = price * Decimal("0.001")
                        return price - spread, price + spread
            
            return Decimal("0"), Decimal("0")
            
        except Exception as e:
            self.log(f"[OSTIUM] 가격 조회 실패: {e}")
            return Decimal("0"), Decimal("0")
    
    async def get_position(self, asset: str = "BTC") -> Optional[Dict]:
        """현재 포지션 조회"""
        try:
            if not hasattr(self.sdk, 'subgraph'):
                return None
            
            trades = self.sdk.subgraph.get_open_trades(self.public_address)
            if asyncio.iscoroutine(trades):
                trades = await trades
            
            if not trades:
                return None
            
            pair_index = OSTIUM_PAIRS.get(asset, {}).get('pair_index', -1)
            
            for trade in trades:
                trade_pair = trade.get('pair', {}).get('id', -1)
                if int(trade_pair) == pair_index:
                    collateral = Decimal(str(trade.get('collateral', 0)))
                    leverage = Decimal(str(trade.get('leverage', 1)))
                    open_price = Decimal(str(trade.get('openPrice', 0)))
                    is_long = trade.get('buy', True)
                    
                    # PnL 계산
                    bid, ask = await self.get_price(asset)
                    current_price = bid if is_long else ask
                    
                    if open_price > 0 and current_price > 0:
                        if is_long:
                            pnl_percent = ((current_price - open_price) / open_price) * leverage * 100
                        else:
                            pnl_percent = ((open_price - current_price) / open_price) * leverage * 100
                    else:
                        pnl_percent = Decimal("0")
                    
                    return {
                        'collateral': collateral,
                        'leverage': leverage,
                        'entry_price': open_price,
                        'is_long': is_long,
                        'pair_id': trade_pair,
                        'trade_index': trade.get('index', 0),
                        'pnl_percent': pnl_percent,
                        'current_price': current_price,
                    }
            
            return None
            
        except Exception as e:
            self.log(f"[OSTIUM] 포지션 조회 실패: {e}")
            return None
    
    async def open_position(self, asset: str, collateral: Decimal, leverage: int, is_long: bool) -> Dict:
        """포지션 오픈"""
        try:
            pair_info = OSTIUM_PAIRS.get(asset)
            if not pair_info:
                return {'error': f'지원하지 않는 자산: {asset}'}
            
            pair_index = pair_info['pair_index']
            direction = "롱" if is_long else "숏"
            
            # 가격 조회
            bid, ask = await self.get_price(asset)
            price = ask if is_long else bid
            
            if price <= 0:
                return {'error': '가격 조회 실패'}
            
            self.log(f"[OSTIUM] {direction} 진입 중... ${collateral} × {leverage}x @ ${price:.2f}")
            
            receipt = None
            
            # SDK 메서드 시도
            if hasattr(self.sdk, 'ostium') and hasattr(self.sdk.ostium, 'perform_trade'):
                trade_params = {
                    'collateral': float(collateral),
                    'leverage': leverage,
                    'asset_type': pair_index,
                    'direction': is_long,
                    'order_type': 'MARKET'
                }
                self.sdk.ostium.set_slippage_percentage(1.0)
                receipt = self.sdk.ostium.perform_trade(trade_params, at_price=float(price))
                if asyncio.iscoroutine(receipt):
                    receipt = await receipt
            
            if receipt:
                tx_hash = ""
                if hasattr(receipt, 'transactionHash'):
                    tx_hash = receipt.transactionHash.hex()
                elif isinstance(receipt, dict):
                    tx_hash = receipt.get('transactionHash', '')
                
                self.log(f"[OSTIUM] ✅ {direction} 진입 완료!")
                await send_telegram(f"🟢 <b>Ostium {direction}</b>\n담보: ${collateral}\n레버리지: {leverage}x\n가격: ${price:.2f}")
                return {'success': True, 'tx_hash': tx_hash}
            
            return {'error': '트랜잭션 실패'}
            
        except Exception as e:
            self.log(f"[OSTIUM] 진입 실패: {e}")
            return {'error': str(e)}
    
    async def close_position(self, pair_id: int, trade_index: int) -> Dict:
        """포지션 청산"""
        try:
            self.log(f"[OSTIUM] 포지션 청산 중...")
            
            receipt = None
            
            if hasattr(self.sdk, 'ostium') and hasattr(self.sdk.ostium, 'close_trade'):
                receipt = self.sdk.ostium.close_trade(pair_id, trade_index)
                if asyncio.iscoroutine(receipt):
                    receipt = await receipt
            
            if receipt:
                self.log(f"[OSTIUM] ✅ 청산 완료!")
                await send_telegram("🔴 <b>Ostium 청산 완료</b>")
                return {'success': True}
            
            return {'error': '청산 실패'}
            
        except Exception as e:
            self.log(f"[OSTIUM] 청산 실패: {e}")
            return {'error': str(e)}


# ============================================
# Extended 클라이언트
# ============================================
class ExtendedClient:
    """Extended Exchange 클라이언트"""
    
    def __init__(self, callback=None):
        self.trading_client: Optional[PerpetualTradingClient] = None
        self.callback = callback
        
    def log(self, msg):
        if self.callback:
            self.callback(msg)
    
    async def init(self) -> bool:
        """초기화"""
        if not EXTENDED_SDK_AVAILABLE:
            self.log("[EXTENDED] ❌ SDK 미설치")
            return False
        
        if not EXTENDED_API_KEY or not EXTENDED_PRIVATE_KEY:
            self.log("[EXTENDED] ❌ API 키 미설정")
            return False
        
        try:
            stark_account = StarkPerpetualAccount(
                vault=EXTENDED_VAULT,
                private_key=EXTENDED_PRIVATE_KEY,
                public_key=EXTENDED_PUBLIC_KEY,
                api_key=EXTENDED_API_KEY,
            )
            
            config = X10_MAINNET if USE_MAINNET else X10_TESTNET
            self.trading_client = PerpetualTradingClient(config, stark_account)
            
            network = "메인넷" if USE_MAINNET else "테스트넷"
            self.log(f"[EXTENDED] ✅ {network} 연결 성공")
            return True
            
        except Exception as e:
            self.log(f"[EXTENDED] ❌ 초기화 실패: {e}")
            return False
    
    async def get_price(self, market: str = "BTC-USD") -> Tuple[Decimal, Decimal]:
        """가격 조회 (bid, ask)"""
        order_book = None
        try:
            config = X10_MAINNET if USE_MAINNET else X10_TESTNET
            order_book = await asyncio.wait_for(
                OrderBook.create(config, market, start=True),
                timeout=5.0
            )
            await asyncio.sleep(0.5)
            
            best_bid = order_book.best_bid()
            best_ask = order_book.best_ask()
            
            bid = Decimal(str(best_bid.price)) if best_bid else Decimal("0")
            ask = Decimal(str(best_ask.price)) if best_ask else Decimal("0")
            
            return bid, ask
            
        except Exception as e:
            self.log(f"[EXTENDED] 가격 조회 실패: {e}")
            return Decimal("0"), Decimal("0")
        finally:
            if order_book:
                try:
                    await order_book.close()
                except:
                    pass
    
    async def get_position(self, market: str = "BTC-USD") -> Optional[Dict]:
        """현재 포지션 조회"""
        try:
            response = await asyncio.wait_for(
                self.trading_client.account.get_positions(market_names=[market]),
                timeout=10.0
            )
            
            positions = response.data if hasattr(response, 'data') else response
            
            for pos in positions:
                size = Decimal(str(pos.size))
                if size == 0:
                    continue
                
                side = pos.side if isinstance(pos.side, str) else pos.side.value
                is_long = side.upper() in ("LONG", "BUY")
                
                return {
                    'size': abs(size),
                    'entry_price': Decimal(str(getattr(pos, 'open_price', 0) or 0)),
                    'unrealized_pnl': Decimal(str(getattr(pos, 'unrealised_pnl', 0) or 0)),
                    'is_long': is_long,
                    'leverage': Decimal(str(getattr(pos, 'leverage', 1) or 1)),
                }
            
            return None
            
        except Exception as e:
            self.log(f"[EXTENDED] 포지션 조회 실패: {e}")
            return None
    
    async def open_position(self, market: str, amount: Decimal, is_long: bool, slippage: Decimal = Decimal("0.5")) -> Dict:
        """포지션 오픈"""
        try:
            direction = "롱" if is_long else "숏"
            
            bid, ask = await self.get_price(market)
            
            if is_long:
                price = ask * (Decimal("1") + slippage / Decimal("100"))
                side = OrderSide.BUY
            else:
                price = bid * (Decimal("1") - slippage / Decimal("100"))
                side = OrderSide.SELL
            
            price = price.quantize(Decimal("0.1"), ROUND_DOWN)
            
            if price <= 0:
                return {'error': '가격 조회 실패'}
            
            self.log(f"[EXTENDED] {direction} 진입 중... {amount} @ ${price:.2f}")
            
            order = await self.trading_client.place_order(
                market_name=market,
                amount_of_synthetic=amount,
                price=price,
                side=side,
                time_in_force=TimeInForce.IOC,
                post_only=False,
            )
            
            self.log(f"[EXTENDED] ✅ {direction} 진입 완료!")
            await send_telegram(f"🟢 <b>Extended {direction}</b>\n수량: {amount}\n가격: ${price:.2f}")
            return {'success': True, 'order': order}
            
        except Exception as e:
            self.log(f"[EXTENDED] 진입 실패: {e}")
            return {'error': str(e)}
    
    async def close_position(self, market: str, amount: Decimal, is_long: bool, slippage: Decimal = Decimal("0.5")) -> Dict:
        """포지션 청산"""
        try:
            bid, ask = await self.get_price(market)
            
            if is_long:
                # 롱 청산 = 매도
                price = bid * (Decimal("1") - slippage / Decimal("100"))
                side = OrderSide.SELL
            else:
                # 숏 청산 = 매수
                price = ask * (Decimal("1") + slippage / Decimal("100"))
                side = OrderSide.BUY
            
            price = price.quantize(Decimal("0.1"), ROUND_DOWN)
            
            self.log(f"[EXTENDED] 청산 중... {amount} @ ${price:.2f}")
            
            order = await self.trading_client.place_order(
                market_name=market,
                amount_of_synthetic=amount,
                price=price,
                side=side,
                time_in_force=TimeInForce.IOC,
                reduce_only=True,
                post_only=False,
            )
            
            self.log(f"[EXTENDED] ✅ 청산 완료!")
            await send_telegram("🔴 <b>Extended 청산 완료</b>")
            return {'success': True, 'order': order}
            
        except Exception as e:
            self.log(f"[EXTENDED] 청산 실패: {e}")
            return {'error': str(e)}


# ============================================
# 크로스 헤지 봇
# ============================================
class CrossHedgeBot:
    """크로스 헤지 봇 (Ostium × Extended)"""
    
    def __init__(self, callback=None, asset: str = "SOL"):
        self.callback = callback
        self.asset = asset.upper()
        self.market = OSTIUM_PAIRS.get(self.asset, {}).get('extended_market', f"{self.asset}-USD")
        
        self.ostium = OstiumClient(callback=self._log_wrapper("OSTIUM"))
        self.extended = ExtendedClient(callback=self._log_wrapper("EXTENDED"))
        
        self.running = False
        self.loop = None
        self.thread = None
        
        # 설정 (마진 기반 통일)
        self.margin_usd = Decimal("200")      # 마진 (담보) 금액 USD
        self.leverage = 10                     # 레버리지
        self.pnl_threshold = Decimal("10")    # PnL 임계값 (%)
        self.price_divergence_threshold = Decimal("0.5")  # 가격 괴리 임계값 (%)
        self.check_interval = 30              # 모니터링 간격 (초)
        
        # 계산된 값 (VALUE = MARGIN × LEVERAGE)
        self.collateral_usd = Decimal("200")  # Ostium 담보
        self.position_size = Decimal("0")     # Extended 수량 (가격 기준 계산)
        
        # 상태
        self.ostium_position = None
        self.extended_position = None
        self.last_prices = {'ostium': Decimal("0"), 'extended': Decimal("0")}
        
    def _log_wrapper(self, source: str):
        """로그 래퍼"""
        def log(msg):
            if self.callback:
                self.callback('log', f"[{source}] {msg}" if f"[{source}]" not in msg else msg)
        return log
    
    def log(self, msg):
        if self.callback:
            self.callback('log', msg)
    
    def start(self):
        """봇 시작"""
        if self.running:
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()
    
    def stop(self):
        """봇 정지"""
        self.running = False
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)
    
    def _run_loop(self):
        """이벤트 루프 실행"""
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        
        try:
            self.loop.run_until_complete(self._main_loop())
        except Exception as e:
            self.log(f"[ERROR] 루프 오류: {e}")
        finally:
            self.loop.close()
    
    async def _main_loop(self):
        """메인 봇 루프"""
        value_usd = self.margin_usd * self.leverage
        
        self.log("=" * 50)
        self.log("🔀 크로스 헤지 봇 시작")
        self.log("=" * 50)
        self.log(f"자산: {self.asset} ({self.market})")
        self.log(f"헤지 방향: {HEDGE_DIRECTION}")
        self.log("")
        self.log(f"📊 포지션 설정:")
        self.log(f"   MARGIN: ${self.margin_usd}")
        self.log(f"   LEVERAGE: {self.leverage}x")
        self.log(f"   VALUE: ${value_usd}")
        self.log(f"   SIZE: (가격 조회 후 계산)")
        self.log("")
        self.log(f"PnL 임계값: ±{self.pnl_threshold}%")
        self.log("")
        
        # 1. 초기화
        self.log("[INIT] 클라이언트 초기화 중...")
        
        ostium_ok = await self.ostium.init()
        if not ostium_ok:
            self.log("[ERROR] Ostium 초기화 실패")
            self.callback('status', "Ostium 초기화 실패")
            return
        
        extended_ok = await self.extended.init()
        if not extended_ok:
            self.log("[ERROR] Extended 초기화 실패")
            self.callback('status', "Extended 초기화 실패")
            return
        
        self.log("[INIT] ✅ 양쪽 거래소 연결 완료!")
        await send_telegram("🟢 <b>크로스 헤지 봇 시작</b>\n양쪽 거래소 연결 완료")
        
        # 2. 메인 루프
        while self.running:
            try:
                await self._check_and_manage_positions()
                
                for _ in range(self.check_interval):
                    if not self.running:
                        break
                    await asyncio.sleep(1)
                    
            except Exception as e:
                self.log(f"[ERROR] 루프 오류: {e}")
                await asyncio.sleep(5)
        
        self.log("[INFO] 봇 종료됨")
        self.callback('status', "정지됨")
    
    async def _check_and_manage_positions(self):
        """포지션 확인 및 관리"""
        # 가격 조회
        ostium_bid, ostium_ask = await self.ostium.get_price(self.asset)
        extended_bid, extended_ask = await self.extended.get_price(self.market)
        
        if ostium_bid == 0 or extended_bid == 0:
            self.log("[WARNING] 가격 조회 실패")
            return
        
        ostium_mid = (ostium_bid + ostium_ask) / 2
        extended_mid = (extended_bid + extended_ask) / 2
        
        self.last_prices = {'ostium': ostium_mid, 'extended': extended_mid}
        
        # 가격 괴리 확인
        price_diff_pct = abs(ostium_mid - extended_mid) / ostium_mid * 100
        
        if price_diff_pct > self.price_divergence_threshold:
            self.log(f"[WARNING] ⚠️ 가격 괴리: {price_diff_pct:.2f}%")
            self.log(f"  Ostium: ${ostium_mid:.2f} | Extended: ${extended_mid:.2f}")
        
        # 포지션 조회
        self.ostium_position = await self.ostium.get_position(self.asset)
        self.extended_position = await self.extended.get_position(self.market)
        
        # 상태 업데이트
        self._update_ui()
        
        # 포지션 관리
        has_ostium = self.ostium_position is not None
        has_extended = self.extended_position is not None
        
        if not has_ostium and not has_extended:
            # 양쪽 모두 포지션 없음 → 진입
            self.callback('status', "진입 중...")
            await self._open_hedge_positions()
            
        elif has_ostium and has_extended:
            # 양쪽 모두 포지션 있음 → PnL 확인
            self.callback('status', "모니터링 중...")
            await self._check_pnl_and_rebalance()
            
        else:
            # 한쪽만 포지션 있음 → 경고
            self.log("[WARNING] ⚠️ 헤지 불균형!")
            if has_ostium:
                self.log("  Ostium: 포지션 있음 | Extended: 포지션 없음")
            else:
                self.log("  Ostium: 포지션 없음 | Extended: 포지션 있음")
            self.callback('status', "헤지 불균형!")
            await send_telegram("⚠️ <b>헤지 불균형 감지!</b>\n한쪽 거래소에만 포지션이 있습니다.")
    
    async def _open_hedge_positions(self):
        """헤지 포지션 오픈"""
        self.log("[ENTRY] 🎯 헤지 포지션 진입 중...")
        
        # VALUE 계산
        value_usd = self.margin_usd * self.leverage
        self.log(f"[INFO] MARGIN: ${self.margin_usd} × {self.leverage}x = VALUE: ${value_usd}")
        
        if HEDGE_DIRECTION == "OSTIUM_LONG":
            ostium_long = True
            extended_long = False
        else:
            ostium_long = False
            extended_long = True
        
        # Extended 가격 조회하여 수량 계산
        ext_bid, ext_ask = await self.extended.get_price(self.market)
        if ext_bid <= 0 or ext_ask <= 0:
            self.log("[ERROR] Extended 가격 조회 실패")
            return
        
        ext_price = ext_ask if extended_long else ext_bid
        
        # Extended 수량 계산: VALUE / PRICE
        self.position_size = (value_usd / ext_price).quantize(Decimal("0.0001"), ROUND_DOWN)
        
        self.log(f"[INFO] Extended SIZE: {self.position_size} {self.asset} (가격: ${ext_price:.2f})")
        
        # Ostium 진입
        self.log(f"[ENTRY] Ostium {'롱' if ostium_long else '숏'} 진입...")
        ostium_result = await self.ostium.open_position(
            asset=self.asset,
            collateral=self.margin_usd,  # 마진 = 담보
            leverage=self.leverage,
            is_long=ostium_long
        )
        
        if 'error' in ostium_result:
            self.log(f"[ERROR] Ostium 진입 실패: {ostium_result['error']}")
            return
        
        await asyncio.sleep(2)
        
        # Extended 진입
        self.log(f"[ENTRY] Extended {'롱' if extended_long else '숏'} 진입...")
        extended_result = await self.extended.open_position(
            market=self.market,
            amount=self.position_size,
            is_long=extended_long
        )
        
        if 'error' in extended_result:
            self.log(f"[ERROR] Extended 진입 실패: {extended_result['error']}")
            # Ostium 포지션 청산 시도
            self.log("[INFO] Ostium 포지션 롤백...")
            pos = await self.ostium.get_position(self.asset)
            if pos:
                await self.ostium.close_position(pos['pair_id'], pos['trade_index'])
            return
        
        self.log("[ENTRY] ✅ 크로스 헤지 진입 완료!")
        self.log(f"[INFO] 양쪽 VALUE: ${value_usd} | SIZE: {self.position_size} {self.asset}")
        
        direction = "롱/숏" if ostium_long else "숏/롱"
        await send_telegram(
            f"🎯 <b>크로스 헤지 진입 완료</b>\n"
            f"Ostium: {'롱' if ostium_long else '숏'}\n"
            f"Extended: {'롱' if extended_long else '숏'}\n"
            f"VALUE: ${value_usd}\n"
            f"SIZE: {self.position_size} {self.asset}\n"
            f"MARGIN: ${self.margin_usd}"
        )
    
    async def _check_pnl_and_rebalance(self):
        """PnL 확인 및 리밸런싱"""
        if not self.ostium_position or not self.extended_position:
            return
        
        # Ostium PnL
        ostium_pnl = self.ostium_position.get('pnl_percent', Decimal("0"))
        
        # Extended PnL 계산
        ext_entry = self.extended_position.get('entry_price', Decimal("0"))
        ext_current = self.last_prices['extended']
        ext_leverage = self.extended_position.get('leverage', Decimal("1"))
        ext_is_long = self.extended_position.get('is_long', True)
        
        if ext_entry > 0 and ext_current > 0:
            if ext_is_long:
                extended_pnl = ((ext_current - ext_entry) / ext_entry) * ext_leverage * 100
            else:
                extended_pnl = ((ext_entry - ext_current) / ext_entry) * ext_leverage * 100
        else:
            extended_pnl = Decimal("0")
        
        # 합산 PnL (개념적 - 실제로는 담보 크기가 다를 수 있음)
        combined_pnl = ostium_pnl + extended_pnl
        
        # UI 업데이트
        self.callback('pnl', {
            'ostium': float(ostium_pnl),
            'extended': float(extended_pnl),
            'combined': float(combined_pnl)
        })
        
        # PnL 임계값 체크
        if abs(ostium_pnl) >= self.pnl_threshold or abs(extended_pnl) >= self.pnl_threshold:
            self.log(f"[PNL] ⚠️ 임계값 도달!")
            self.log(f"  Ostium PnL: {ostium_pnl:+.2f}%")
            self.log(f"  Extended PnL: {extended_pnl:+.2f}%")
            self.log(f"  합산 PnL: {combined_pnl:+.2f}%")
            
            # 청산 및 재진입
            await self._close_and_reenter()
    
    async def _close_and_reenter(self):
        """청산 후 재진입"""
        self.log("[REBALANCE] 🔄 리밸런싱 시작...")
        self.callback('status', "리밸런싱 중...")
        
        # 1. 양쪽 청산
        if self.ostium_position:
            await self.ostium.close_position(
                self.ostium_position['pair_id'],
                self.ostium_position['trade_index']
            )
        
        await asyncio.sleep(2)
        
        if self.extended_position:
            await self.extended.close_position(
                self.market,
                self.extended_position['size'],
                self.extended_position['is_long']
            )
        
        await asyncio.sleep(3)
        
        # 2. 재진입
        self.log("[REBALANCE] 재진입 중...")
        await self._open_hedge_positions()
        
        self.log("[REBALANCE] ✅ 리밸런싱 완료!")
        await send_telegram("🔄 <b>리밸런싱 완료</b>\n청산 후 재진입 완료")
    
    async def close_all(self):
        """모든 포지션 청산"""
        self.log("[CLOSE] 전체 청산 시작...")
        
        # Ostium 청산
        pos = await self.ostium.get_position(self.asset)
        if pos:
            await self.ostium.close_position(pos['pair_id'], pos['trade_index'])
        
        await asyncio.sleep(2)
        
        # Extended 청산
        pos = await self.extended.get_position(self.market)
        if pos:
            await self.extended.close_position(self.market, pos['size'], pos['is_long'])
        
        self.log("[CLOSE] ✅ 전체 청산 완료!")
        await send_telegram("🔴 <b>전체 청산 완료</b>")
    
    def _update_ui(self):
        """UI 상태 업데이트"""
        data = {
            'ostium_price': float(self.last_prices['ostium']),
            'extended_price': float(self.last_prices['extended']),
            'ostium_position': self.ostium_position,
            'extended_position': self.extended_position,
        }
        self.callback('update', data)


# ============================================
# GUI
# ============================================
class CrossHedgeGUI:
    """크로스 헤지 봇 GUI"""
    
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("🔀 크로스 헤지 봇 - Ostium × Extended")
        self.root.geometry("950x750")
        self.root.configure(bg='#1e1e1e')
        
        self.bot: Optional[CrossHedgeBot] = None
        self.current_price = Decimal("0")  # 현재 가격 (미리보기용)
        self.setup_ui()
        self.setup_tags()
        
    def setup_ui(self):
        """UI 구성"""
        # 상단 프레임
        top_frame = tk.Frame(self.root, bg='#1e1e1e')
        top_frame.pack(fill=tk.X, padx=10, pady=5)
        
        # 제목
        tk.Label(top_frame, text="🔀 크로스 헤지 봇", font=('Arial', 16, 'bold'),
                bg='#1e1e1e', fg='white').pack(side=tk.LEFT)
        
        # 상태
        self.lbl_status = tk.Label(top_frame, text="● 대기 중", font=('Arial', 12),
                                   bg='#1e1e1e', fg='gray')
        self.lbl_status.pack(side=tk.RIGHT)
        
        # 설정 프레임
        settings_frame = tk.LabelFrame(self.root, text="⚙️ 설정", bg='#2d2d2d', fg='white',
                                       font=('Arial', 10, 'bold'))
        settings_frame.pack(fill=tk.X, padx=10, pady=5)
        
        # 설정 그리드
        row = 0
        
        tk.Label(settings_frame, text="자산:", bg='#2d2d2d', fg='white').grid(row=row, column=0, padx=5, pady=3, sticky='e')
        self.combo_asset = ttk.Combobox(settings_frame, values=list(OSTIUM_PAIRS.keys()), width=8)
        self.combo_asset.set("SOL")
        self.combo_asset.grid(row=row, column=1, padx=5, pady=3)
        self.combo_asset.bind('<<ComboboxSelected>>', self.on_asset_change)
        
        tk.Label(settings_frame, text="마진(USD):", bg='#2d2d2d', fg='#00ff88').grid(row=row, column=2, padx=5, pady=3, sticky='e')
        self.entry_margin = tk.Entry(settings_frame, width=10)
        self.entry_margin.insert(0, "200")
        self.entry_margin.grid(row=row, column=3, padx=5, pady=3)
        self.entry_margin.bind('<KeyRelease>', self.calc_position_preview)
        
        tk.Label(settings_frame, text="레버리지:", bg='#2d2d2d', fg='#00ff88').grid(row=row, column=4, padx=5, pady=3, sticky='e')
        self.entry_leverage = tk.Entry(settings_frame, width=8)
        self.entry_leverage.insert(0, "10")
        self.entry_leverage.grid(row=row, column=5, padx=5, pady=3)
        self.entry_leverage.bind('<KeyRelease>', self.calc_position_preview)
        
        tk.Label(settings_frame, text="PnL 임계값(%):", bg='#2d2d2d', fg='white').grid(row=row, column=6, padx=5, pady=3, sticky='e')
        self.entry_pnl = tk.Entry(settings_frame, width=8)
        self.entry_pnl.insert(0, "10")
        self.entry_pnl.grid(row=row, column=7, padx=5, pady=3)
        
        row = 1
        
        tk.Label(settings_frame, text="헤지 방향:", bg='#2d2d2d', fg='white').grid(row=row, column=0, padx=5, pady=3, sticky='e')
        self.combo_direction = ttk.Combobox(settings_frame, values=["OSTIUM_LONG", "OSTIUM_SHORT"], width=12)
        self.combo_direction.set(HEDGE_DIRECTION)
        self.combo_direction.grid(row=row, column=1, padx=5, pady=3)
        
        # 계산된 포지션 미리보기
        tk.Label(settings_frame, text="📊 예상:", bg='#2d2d2d', fg='yellow').grid(row=row, column=2, padx=5, pady=3, sticky='e')
        self.lbl_preview = tk.Label(settings_frame, text="VALUE: $- | SIZE: - | MARGIN: $-", 
                                    bg='#2d2d2d', fg='#aaaaaa', font=('Consolas', 9))
        self.lbl_preview.grid(row=row, column=3, columnspan=5, padx=5, pady=3, sticky='w')
        
        # 포지션 정보 프레임
        pos_frame = tk.Frame(self.root, bg='#1e1e1e')
        pos_frame.pack(fill=tk.X, padx=10, pady=5)
        
        # Ostium 포지션
        ostium_frame = tk.LabelFrame(pos_frame, text="🔷 Ostium (Arbitrum)", bg='#2d2d2d', fg='#00bfff',
                                     font=('Arial', 10, 'bold'))
        ostium_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        self.lbl_ostium_price = tk.Label(ostium_frame, text="PRICE: $-", bg='#2d2d2d', fg='white',
                                         font=('Consolas', 10))
        self.lbl_ostium_price.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_ostium_direction = tk.Label(ostium_frame, text="방향: -", bg='#2d2d2d', fg='white',
                                             font=('Consolas', 10))
        self.lbl_ostium_direction.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_ostium_value = tk.Label(ostium_frame, text="VALUE: $-", bg='#2d2d2d', fg='#00ff88',
                                         font=('Consolas', 10, 'bold'))
        self.lbl_ostium_value.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_ostium_size = tk.Label(ostium_frame, text="SIZE: -", bg='#2d2d2d', fg='white',
                                        font=('Consolas', 10))
        self.lbl_ostium_size.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_ostium_margin = tk.Label(ostium_frame, text="MARGIN: $-", bg='#2d2d2d', fg='white',
                                          font=('Consolas', 10))
        self.lbl_ostium_margin.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_ostium_pnl = tk.Label(ostium_frame, text="PnL: -", bg='#2d2d2d', fg='white',
                                       font=('Consolas', 10, 'bold'))
        self.lbl_ostium_pnl.pack(anchor='w', padx=5, pady=2)
        
        # Extended 포지션
        extended_frame = tk.LabelFrame(pos_frame, text="🔶 Extended (StarkNet)", bg='#2d2d2d', fg='#ff9800',
                                       font=('Arial', 10, 'bold'))
        extended_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        self.lbl_extended_price = tk.Label(extended_frame, text="PRICE: $-", bg='#2d2d2d', fg='white',
                                           font=('Consolas', 10))
        self.lbl_extended_price.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_extended_direction = tk.Label(extended_frame, text="방향: -", bg='#2d2d2d', fg='white',
                                               font=('Consolas', 10))
        self.lbl_extended_direction.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_extended_value = tk.Label(extended_frame, text="VALUE: $-", bg='#2d2d2d', fg='#00ff88',
                                           font=('Consolas', 10, 'bold'))
        self.lbl_extended_value.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_extended_size = tk.Label(extended_frame, text="SIZE: -", bg='#2d2d2d', fg='white',
                                          font=('Consolas', 10))
        self.lbl_extended_size.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_extended_margin = tk.Label(extended_frame, text="MARGIN: $-", bg='#2d2d2d', fg='white',
                                            font=('Consolas', 10))
        self.lbl_extended_margin.pack(anchor='w', padx=5, pady=2)
        
        self.lbl_extended_pnl = tk.Label(extended_frame, text="PnL: -", bg='#2d2d2d', fg='white',
                                         font=('Consolas', 10, 'bold'))
        self.lbl_extended_pnl.pack(anchor='w', padx=5, pady=2)
        
        # 합산 정보
        combined_frame = tk.LabelFrame(pos_frame, text="📊 합산", bg='#2d2d2d', fg='#00ff88',
                                       font=('Arial', 10, 'bold'))
        combined_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5)
        
        self.lbl_total_value = tk.Label(combined_frame, text="총 VALUE: $-", bg='#2d2d2d', fg='#00ff88',
                                        font=('Consolas', 11, 'bold'))
        self.lbl_total_value.pack(anchor='w', padx=5, pady=3)
        
        self.lbl_total_margin = tk.Label(combined_frame, text="총 MARGIN: $-", bg='#2d2d2d', fg='white',
                                         font=('Consolas', 10))
        self.lbl_total_margin.pack(anchor='w', padx=5, pady=3)
        
        self.lbl_combined_pnl = tk.Label(combined_frame, text="합산 PnL: -", bg='#2d2d2d', fg='white',
                                         font=('Consolas', 12, 'bold'))
        self.lbl_combined_pnl.pack(anchor='w', padx=5, pady=5)
        
        self.lbl_price_diff = tk.Label(combined_frame, text="가격 괴리: -", bg='#2d2d2d', fg='#aaaaaa',
                                       font=('Consolas', 9))
        self.lbl_price_diff.pack(anchor='w', padx=5, pady=2)
        
        # 버튼 프레임
        btn_frame = tk.Frame(self.root, bg='#1e1e1e')
        btn_frame.pack(fill=tk.X, padx=10, pady=5)
        
        self.btn_start = tk.Button(btn_frame, text="▶ 시작", command=self.start_bot,
                                   bg='#00aa00', fg='white', width=12)
        self.btn_start.pack(side=tk.LEFT, padx=5)
        
        self.btn_stop = tk.Button(btn_frame, text="⏹ 정지", command=self.stop_bot,
                                  bg='#666666', fg='white', width=12, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=5)
        
        self.btn_close = tk.Button(btn_frame, text="🔴 전체 청산", command=self.close_all,
                                   bg='#cc0000', fg='white', width=12)
        self.btn_close.pack(side=tk.LEFT, padx=5)
        
        self.btn_clear = tk.Button(btn_frame, text="🗑 로그 지우기", command=self.clear_log,
                                   bg='#444444', fg='white', width=12)
        self.btn_clear.pack(side=tk.RIGHT, padx=5)
        
        # 로그 영역
        log_frame = tk.LabelFrame(self.root, text="📋 로그", bg='#2d2d2d', fg='white',
                                  font=('Arial', 10, 'bold'))
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
        
        self.log_text = scrolledtext.ScrolledText(log_frame, bg='#1a1a1a', fg='#cccccc',
                                                   font=('Consolas', 9), height=20)
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
    def setup_tags(self):
        """로그 태그 설정"""
        self.log_text.tag_config('SUCCESS', foreground='#00ff88')
        self.log_text.tag_config('ERROR', foreground='#ff6b6b')
        self.log_text.tag_config('WARNING', foreground='#ffaa00')
        self.log_text.tag_config('INFO', foreground='gray')
        self.log_text.tag_config('OSTIUM', foreground='#00bfff')
        self.log_text.tag_config('EXTENDED', foreground='#ff9800')
        self.log_text.tag_config('ENTRY', foreground='#00ff88')
        self.log_text.tag_config('EXIT', foreground='#ff6b6b')
        self.log_text.tag_config('PNL', foreground='yellow')
        self.log_text.tag_config('REBALANCE', foreground='#ff00ff')
        
    def log(self, msg):
        """로그 출력"""
        ts = datetime.now().strftime("%H:%M:%S")
        
        tag = None
        for t in ['SUCCESS', 'ERROR', 'WARNING', 'INFO', 'OSTIUM', 'EXTENDED', 
                  'ENTRY', 'EXIT', 'PNL', 'REBALANCE']:
            if f'[{t}]' in msg:
                tag = t
                break
        
        self.log_text.insert(tk.END, f"[{ts}] {msg}\n", tag)
        self.log_text.see(tk.END)
        
    def callback(self, event, data):
        """봇 콜백"""
        if event == 'log':
            self.root.after(0, lambda: self.log(data))
        elif event == 'status':
            self.root.after(0, lambda: self.update_status(data))
        elif event == 'pnl':
            self.root.after(0, lambda: self.update_pnl(data))
        elif event == 'update':
            # 가격 저장 (미리보기용)
            price = data.get('extended_price', 0) or data.get('ostium_price', 0)
            if price > 0:
                self.current_price = Decimal(str(price))
                self.root.after(0, self.calc_position_preview)
            self.root.after(0, lambda: self.update_positions(data))
    
    def update_status(self, status):
        """상태 업데이트"""
        if "대기" in status or "중" in status:
            self.lbl_status.config(text=f"⏳ {status}", fg='yellow')
        elif "모니터링" in status:
            self.lbl_status.config(text=f"👁 {status}", fg='#00ff88')
        elif "실패" in status or "오류" in status:
            self.lbl_status.config(text=f"❌ {status}", fg='#ff6b6b')
        else:
            self.lbl_status.config(text=f"● {status}", fg='white')
    
    def update_pnl(self, data):
        """PnL 업데이트"""
        ostium_pnl = data.get('ostium', 0)
        extended_pnl = data.get('extended', 0)
        combined_pnl = data.get('combined', 0)
        
        color = '#00ff88' if ostium_pnl >= 0 else '#ff6b6b'
        self.lbl_ostium_pnl.config(text=f"PnL: {ostium_pnl:+.2f}%", fg=color)
        
        color = '#00ff88' if extended_pnl >= 0 else '#ff6b6b'
        self.lbl_extended_pnl.config(text=f"PnL: {extended_pnl:+.2f}%", fg=color)
        
        color = '#00ff88' if combined_pnl >= 0 else '#ff6b6b'
        self.lbl_combined_pnl.config(text=f"합산 PnL: {combined_pnl:+.2f}%", fg=color)
    
    def update_positions(self, data):
        """포지션 정보 업데이트 - VALUE/SIZE/MARGIN 형식"""
        asset = self.combo_asset.get()
        
        # 가격
        ostium_price = data.get('ostium_price', 0)
        extended_price = data.get('extended_price', 0)
        
        self.lbl_ostium_price.config(text=f"PRICE: ${ostium_price:,.2f}")
        self.lbl_extended_price.config(text=f"PRICE: ${extended_price:,.2f}")
        
        # 가격 괴리 계산
        if ostium_price > 0 and extended_price > 0:
            price_diff = abs(ostium_price - extended_price) / ostium_price * 100
            diff_color = '#ff6b6b' if price_diff > 0.5 else '#aaaaaa'
            self.lbl_price_diff.config(text=f"가격 괴리: {price_diff:.3f}%", fg=diff_color)
        
        # Ostium 포지션
        ostium_pos = data.get('ostium_position')
        ostium_value = Decimal("0")
        ostium_margin = Decimal("0")
        
        if ostium_pos:
            direction = "🟢 LONG" if ostium_pos.get('is_long') else "🔴 SHORT"
            self.lbl_ostium_direction.config(text=f"방향: {direction}",
                                             fg='#00ff88' if ostium_pos.get('is_long') else '#ff6b6b')
            
            ostium_margin = Decimal(str(ostium_pos.get('collateral', 0)))
            leverage = Decimal(str(ostium_pos.get('leverage', 1)))
            ostium_value = ostium_margin * leverage
            entry_price = Decimal(str(ostium_pos.get('entry_price', 0)))
            
            if entry_price > 0:
                size = ostium_value / entry_price
                self.lbl_ostium_size.config(text=f"SIZE: {size:.4f} {asset}")
            else:
                self.lbl_ostium_size.config(text=f"SIZE: - {asset}")
            
            self.lbl_ostium_value.config(text=f"VALUE: ${ostium_value:,.2f}")
            self.lbl_ostium_margin.config(text=f"MARGIN: ${ostium_margin:,.2f}")
        else:
            self.lbl_ostium_direction.config(text="방향: 없음", fg='gray')
            self.lbl_ostium_value.config(text="VALUE: $0.00")
            self.lbl_ostium_size.config(text=f"SIZE: 0.0000 {asset}")
            self.lbl_ostium_margin.config(text="MARGIN: $0.00")
        
        # Extended 포지션
        extended_pos = data.get('extended_position')
        extended_value = Decimal("0")
        extended_margin = Decimal("0")
        
        if extended_pos:
            direction = "🟢 LONG" if extended_pos.get('is_long') else "🔴 SHORT"
            self.lbl_extended_direction.config(text=f"방향: {direction}",
                                               fg='#00ff88' if extended_pos.get('is_long') else '#ff6b6b')
            
            size = Decimal(str(extended_pos.get('size', 0)))
            leverage = Decimal(str(extended_pos.get('leverage', 1)))
            entry_price = Decimal(str(extended_pos.get('entry_price', 0)))
            
            if entry_price > 0:
                extended_value = size * entry_price
                extended_margin = extended_value / leverage if leverage > 0 else extended_value
            
            self.lbl_extended_size.config(text=f"SIZE: {size:.4f} {asset}")
            self.lbl_extended_value.config(text=f"VALUE: ${extended_value:,.2f}")
            self.lbl_extended_margin.config(text=f"MARGIN: ${extended_margin:,.2f}")
        else:
            self.lbl_extended_direction.config(text="방향: 없음", fg='gray')
            self.lbl_extended_value.config(text="VALUE: $0.00")
            self.lbl_extended_size.config(text=f"SIZE: 0.0000 {asset}")
            self.lbl_extended_margin.config(text="MARGIN: $0.00")
        
        # 합산 정보
        total_value = ostium_value + extended_value
        total_margin = ostium_margin + extended_margin
        
        self.lbl_total_value.config(text=f"총 VALUE: ${total_value:,.2f}")
        self.lbl_total_margin.config(text=f"총 MARGIN: ${total_margin:,.2f}")
    
    def on_asset_change(self, event=None):
        """자산 변경 시 미리보기 업데이트"""
        self.calc_position_preview()
    
    def calc_position_preview(self, event=None):
        """포지션 미리보기 계산"""
        try:
            margin = Decimal(self.entry_margin.get() or "0")
            leverage = int(self.entry_leverage.get() or "1")
            asset = self.combo_asset.get()
            
            value = margin * leverage
            
            # 현재 가격이 있으면 SIZE 계산
            if hasattr(self, 'current_price') and self.current_price > 0:
                size = value / self.current_price
                self.lbl_preview.config(
                    text=f"VALUE: ${value:,.0f} | SIZE: {size:.4f} {asset} | MARGIN: ${margin:,.0f}",
                    fg='#00ff88'
                )
            else:
                self.lbl_preview.config(
                    text=f"VALUE: ${value:,.0f} | SIZE: (가격 필요) | MARGIN: ${margin:,.0f}",
                    fg='yellow'
                )
        except:
            self.lbl_preview.config(text="VALUE: $- | SIZE: - | MARGIN: $-", fg='#aaaaaa')
    
    def start_bot(self):
        """봇 시작"""
        # SDK 확인
        if not OSTIUM_SDK_AVAILABLE:
            messagebox.showerror("오류", "Ostium SDK가 설치되지 않았습니다!\npip install ostium-python-sdk")
            return
        
        if not EXTENDED_SDK_AVAILABLE:
            messagebox.showerror("오류", "Extended SDK가 설치되지 않았습니다!\npip install x10-python-trading-starknet")
            return
        
        # 설정 확인
        if not OSTIUM_PRIVATE_KEY:
            messagebox.showerror("오류", "Ostium 프라이빗 키를 설정하세요!")
            return
        
        if not EXTENDED_API_KEY or not EXTENDED_PRIVATE_KEY:
            messagebox.showerror("오류", "Extended API 키를 설정하세요!")
            return
        
        # 헤지 방향 설정
        global HEDGE_DIRECTION
        HEDGE_DIRECTION = self.combo_direction.get()
        
        # 봇 생성
        asset = self.combo_asset.get()
        self.bot = CrossHedgeBot(callback=self.callback, asset=asset)
        
        # 설정 적용 (마진 기반)
        margin = Decimal(self.entry_margin.get())
        leverage = int(self.entry_leverage.get())
        
        self.bot.margin_usd = margin  # 마진 금액
        self.bot.leverage = leverage
        self.bot.pnl_threshold = Decimal(self.entry_pnl.get())
        
        # Ostium: 담보 = 마진
        self.bot.collateral_usd = margin
        
        # Extended: 수량은 나중에 가격 기준으로 계산
        # (봇 내부에서 계산)
        
        self.bot.start()
        
        self.btn_start.config(state=tk.DISABLED)
        self.btn_stop.config(state=tk.NORMAL)
        
        self.log(f"[INFO] 마진: ${margin} | 레버리지: {leverage}x | VALUE: ${margin * leverage}")
        
    def stop_bot(self):
        """봇 정지"""
        if self.bot:
            self.bot.stop()
        
        self.btn_start.config(state=tk.NORMAL)
        self.btn_stop.config(state=tk.DISABLED)
        self.update_status("정지됨")
        
    def close_all(self):
        """전체 청산"""
        if not self.bot:
            messagebox.showwarning("경고", "봇이 실행 중이지 않습니다")
            return
        
        if messagebox.askyesno("확인", "양쪽 거래소의 모든 포지션을 청산하시겠습니까?"):
            threading.Thread(target=self._do_close_all, daemon=True).start()
    
    def _do_close_all(self):
        """비동기 청산 실행"""
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self.bot.close_all())
        except Exception as e:
            self.log(f"[ERROR] 청산 오류: {e}")
        finally:
            loop.close()
    
    def clear_log(self):
        """로그 지우기"""
        self.log_text.delete(1.0, tk.END)
    
    def run(self):
        """GUI 실행"""
        network = "메인넷" if USE_MAINNET else "테스트넷"
        
        self.log("=" * 55)
        self.log(f"🔀 크로스 헤지 봇 v1.0 ({network})")
        self.log("=" * 55)
        self.log("")
        self.log("[INFO] Ostium (Arbitrum) + Extended (StarkNet) 통합")
        self.log("[INFO] 전략: 서로 다른 거래소에서 반대 포지션")
        self.log("")
        self.log("[INFO] 장점:")
        self.log("[INFO]  • 거래소 리스크 분산")
        self.log("[INFO]  • 양쪽 OI 파밍 리워드 획득")
        self.log("[INFO]  • 청산 리스크 분산")
        self.log("")
        self.log("[WARNING] ⚠️ 주의사항:")
        self.log("[WARNING]  • 가격 괴리 발생 가능")
        self.log("[WARNING]  • 테스트넷에서 충분히 테스트 후 사용")
        self.log("")
        
        # SDK 상태 표시
        self.log(f"[INFO] Ostium SDK: {'✅ 로드됨' if OSTIUM_SDK_AVAILABLE else '❌ 미설치'}")
        self.log(f"[INFO] Extended SDK: {'✅ 로드됨' if EXTENDED_SDK_AVAILABLE else '❌ 미설치'}")
        self.log("")
        
        self.root.mainloop()


# ============================================
# 메인
# ============================================
if __name__ == "__main__":
    print("=" * 60)
    print("🔀 크로스 헤지 봇 - Ostium × Extended")
    print("=" * 60)
    
    if not OSTIUM_SDK_AVAILABLE:
        print("⚠️ Ostium SDK 설치 필요: pip install ostium-python-sdk")
    
    if not EXTENDED_SDK_AVAILABLE:
        print("⚠️ Extended SDK 설치 필요: pip install x10-python-trading-starknet")
    
    print()
    
    app = CrossHedgeGUI()
    app.run()
