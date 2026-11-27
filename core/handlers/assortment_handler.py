"""
Обработчик команд ассортимента
"""

import asyncio
import json
import re
import logging
import aiohttp
from datetime import datetime
from telegram import Update
from telegram.error import NetworkError, TimedOut
from telegram.ext import ContextTypes

from services.telegram_client import TelegramClientService
from services.moy_sklad import MoySkladAPI

logger = logging.getLogger(__name__)

class AssortmentHandler:
    """Обработчик команд ассортимента"""
    
    def __init__(self, telegram_client: TelegramClientService, moy_sklad: MoySkladAPI, config: dict):
        self.telegram_client = telegram_client
        self.moy_sklad = moy_sklad
        self.config = config
        self.auto_publish_running = False
        self.publish_lock = asyncio.Lock()

    async def _reply_with_retry(self, update: Update, text: str, attempts: int = 3):
        """Отправляет служебный ответ, переживая краткие сбои Bot API."""
        if not update or not update.message:
            return None

        for attempt in range(1, attempts + 1):
            try:
                return await update.message.reply_text(text)
            except (TimedOut, NetworkError):
                if attempt == attempts:
                    raise
                delay = attempt * 2
                logger.warning(
                    "Bot API недоступен при отправке статуса; повтор %s/%s через %s сек.",
                    attempt + 1,
                    attempts,
                    delay,
                )
                await asyncio.sleep(delay)
    
    async def handle_assortment_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработка команды /assortment"""
        if self.publish_lock.locked():
            await self._reply_with_retry(update, "⏳ Публикация ассортимента уже выполняется")
            return

        try:
            async with self.publish_lock:
                await self._reply_with_retry(update, "🔄 Подготавливаю ассортимент...")

                final_assortment = await self._prepare_assortment2()
                if not final_assortment:
                    await self._reply_with_retry(update, "❌ Не удалось подготовить ассортимент")
                    return

                await self._reply_with_retry(
                    update,
                    "🔄 Публикую ассортимент, пожалуйста ожидайте...",
                )
                await self._publish_assortment2(update, context)
                await self._reply_with_retry(update, "✅ Ассортимент успешно опубликован!")
        except Exception as e:
            logger.exception("❌ Ошибка обработки команды /assortment: %s", e)
            try:
                await self._reply_with_retry(update, "❌ Ошибка публикации ассортимента")
            except Exception:
                logger.exception("Не удалось отправить сообщение об ошибке публикации")
    
    async def handle_update_assortment_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработка команды /updateassortment"""
        try:
            await self._reply_with_retry(update, "🔄 Обновляю ассортимент...")

            await self.refresh_assortment_after_stock_change()

        except Exception as e:
            logger.exception("❌ Ошибка обработки команды /updateassortment: %s", e)
            try:
                await self._reply_with_retry(update, "❌ Ошибка обновления ассортимента")
            except Exception:
                logger.exception("Не удалось отправить сообщение об ошибке обновления")
            return

        # Публикация уже завершена. Сбой Bot API на этом этапе не должен менять
        # её результат и отправлять пользователю ложное сообщение об ошибке.
        try:
            await self._reply_with_retry(update, "✅ Ассортимент успешно обновлен!")
        except Exception:
            logger.exception("Ассортимент обновлён, но финальный статус не отправлен")
    
    
    
    async def handle_inventory_command3(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработка команды /inventory - показывает инвентарь табаков"""
        try:
            await update.message.reply_text("🔄 Загружаю инвентарь...")
            
            # Подготавливаем ассортимент (как в _publish_assortment)
            final_assortment = await self._prepare_assortment2()
            
            if not final_assortment:
                await update.message.reply_text("❌ Не удалось подготовить ассортимент")
                return
            
            # Отправляем каждый бренд отдельным сообщением (как в _publish_assortment)
            for brand_name, brand_data in final_assortment.items():
                whole_packs = brand_data.get("whole_packs", [])
                loose_packs = brand_data.get("loose_packs", [])
                
                if whole_packs or loose_packs:
                    # Формируем сообщение для бренда (как в _format_brand_message)
                    message = self._format_inventory_message(brand_name, whole_packs, loose_packs)
                    
                    # Отправляем в чат с ботом
                    await update.message.reply_text(message)
                    
                    # Задержка между сообщениями
                    await asyncio.sleep(1)
            
            await update.message.reply_text("✅ Инвентарь загружен!")
            
        except Exception as e:
            logger.error(f"❌ Ошибка обработки команды /inventory: {e}")
            await update.message.reply_text("❌ Ошибка загрузки инвентаря")
            
    async def handle_inventory_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        try:
            await update.message.reply_text("🔄 Загружаю инвентарь...")

        # Печатаем названия и HREF из МойСклад
            import os
            import requests

            api = "https://api.moysklad.ru/api/remap/1.2"
            headers = {
                "Authorization": f"Bearer {os.environ['MOY_SKLAD_TOKEN']}",
            }

            for label, path in [
                ("ОРГАНИЗАЦИИ", "/entity/organization"),
                ("СКЛАДЫ", "/entity/store"),
                ("ПРОЕКТЫ", "/entity/project"),
                ("СТАТУСЫ ЗАКАЗОВ", "/entity/customerorder/metadata"),
            ]:
                response = requests.get(api + path, headers=headers, timeout=30)
                response.raise_for_status()
                data = response.json()

                print(f"\n--- {label} ---", flush=True)

                items = data.get("rows", data.get("states", []))
                for item in items:
                    print(
                        f"{item.get('name')} — {item.get('meta', {}).get('href')}",
                        flush=True,
                    )

            # 1. Обновляем файл
            await self._prepare_assortment2()

            # 2. Читаем файл
            with open("data/finalAssortment.json", "r", encoding="utf-8") as f:
                final_assortment = json.load(f)

            # 3. Отправляем
            for brand_name, brand_data in final_assortment.items():
                whole_packs = brand_data["whole_packs"]["flavour"]
                loose_packs = brand_data["loose_packs"]["flavour"]

                if not whole_packs and not loose_packs:
                    continue

                message = self._format_inventory_message(
                    brand_name,
                    whole_packs,
                    loose_packs
                )

                await update.message.reply_text(message)
                await asyncio.sleep(1)

            await update.message.reply_text("✅ Инвентарь загружен!")

        except Exception as e:
            logger.error(f"❌ Ошибка: {e}")
            await update.message.reply_text("❌ Ошибка загрузки инвентаря")     
            
            
            
            
            
            
            
    def final_assortment2(self):
        # Загружаем маленький файл с брендами
        with open("data/brand.json", "r", encoding="utf-8") as f:
            brands = json.load(f)

        # Загружаем большой файл с остатками
        with open("data/StockData2.json", "r", encoding="utf-8") as f:
            stock_data = json.load(f)

        # Проходим по каждому объекту маленького файла
        for brand_key, brand_info in brands.items():
            brand_name = brand_info["name"]

            # Проходим по каждому объекту большого файла
            for item in stock_data:
                item_name = item["name"]
                item_stock = item["stock"] - item["reserve"]
                if item_stock <= 0:
                    continue

                # Сравниваем название бренда
                if brand_name in item_name:
                    # Получаем "чистое" имя вкуса без бренда и веса
                    flavour_name = item_name
                    if flavour_name.startswith(brand_name):
                        flavour_name = flavour_name[len(brand_name):].strip()

                    # Убираем вес в конце
                    if flavour_name.endswith(brand_info["whole_packs"]["weight"]):
                        flavour_name = flavour_name[:-len(brand_info["whole_packs"]["weight"])].strip()
                    elif flavour_name.endswith(brand_info["loose_packs"]["weight"]):
                        flavour_name = flavour_name[:-len(brand_info["loose_packs"]["weight"])].strip()

                    # Проверяем whole packs
                    if brand_info["whole_packs"]["weight"] in item_name:
                        brand_info["whole_packs"]["flavour"].append({
                            "name": flavour_name,
                            "stock": item_stock
                        })
                    # Проверяем loose packs
                    elif brand_info["loose_packs"]["weight"] in item_name:
                        brand_info["loose_packs"]["flavour"].append({
                            "name": flavour_name,
                            "stock": item_stock
                        })

        # Сохраняем результат в файл
        with open("data/finalAssortment.json", "w", encoding="utf-8") as f:
            for brand_info in brands.values():
                # сортировка целых
                brand_info["whole_packs"]["flavour"].sort(
                key=lambda x: x["name"].lower()
                )

                # сортировка вскрытых
                brand_info["loose_packs"]["flavour"].sort(
                key=lambda x: x["name"].lower()
                )
            json.dump(brands, f, ensure_ascii=False, indent=4)

        return brands
    async def _prepare_assortment2(self):
        """Подготавливает ассортимент - тянет остатки со склада и создает FinalAssortment"""
        try:
            print("🔄 Начинаю подготовку ассортимента...")

            stock_data = await self._get_stock_data2()
            if not stock_data:
                print("❌ Не удалось получить остатки")
                return None

            final_assortment = self.final_assortment2()
            if not final_assortment:
                print("❌ Не удалось сформировать итоговый ассортимент")
                return None
            return final_assortment
        except Exception as e:
            logger.exception("❌ Ошибка подготовки ассортимента: %s", e)
            return None
        
    async def _get_stock_data2(self):
        """Получает актуальный ассортимент асинхронно"""
        print("🔄 Получаю ассортимент...get stoc data 2")
        try:
            logger.info("🔄 Получаю ассортимент...")

            # МЕНЯЕМ ТОЛЬКО URL
            url = "https://api.moysklad.ru/api/remap/1.2/entity/assortment"

            # МЕНЯЕМ ТОЛЬКО ПАРАМЕТРЫ
            params = {
                "filter": "type=variant;stockMode=positiveonly",
                "expand": "product,product.productFolder",
                "limit": 1000
            }

            # ВОТ ОНИ — ТВОИ СТРОКИ (НИКУДА НЕ ДЕЛИСЬ)
            timeout = aiohttp.ClientTimeout(
                total=60,
                connect=15,
                sock_connect=15,
                sock_read=45,
            )
            async with aiohttp.ClientSession(timeout=timeout) as session:
                headers = {
                    'Authorization': f'Bearer {self.config["moy_sklad_token"]}',
                    'Content-Type': 'application/json'
                }

                async with session.get(url, headers=headers, params=params) as response:
                    if response.status == 200:
                        data = await response.json()
                        cleaned = []
                        for item in data.get("rows", []):
                            cleaned.append({
                                "name": item.get("name"),
                                "stock": item.get("stock"),
                                "reserve": item.get("reserve"),
                                "inTransit": item.get("inTransit"),
                                "quantity": item.get("quantity"),
                            })

                        stock_file = self.config['stock_data_file2']
                        with open(stock_file, "w", encoding="utf-8") as f:
                            json.dump(cleaned, f, ensure_ascii=False, indent=2)
                        return data
                    else:
                        error_text = await response.text()
                        logger.error(f"❌ Ошибка API: {response.status} - {error_text}")
                    return None

        except asyncio.TimeoutError:
            logger.error("❌ МойСклад не ответил за 60 секунд")
        except Exception as e:
            logger.exception("❌ Ошибка получения ассортимента: %s", e)
        return None
    
    def format_name(self, name):
        if "(" in name:
            main, rest = name.split("(", 1)
            return f"**{main.strip()}** ({rest}"
        return f"**{name}**"
    
    def _format_brand_message2(self, brand_name, whole_packs, loose_packs):
        """Форматирование сообщения для бренда"""

        # Заголовок
        message = f"▪️**{brand_name.upper()}**▪️\n\n"

        # Целые банки
        for flavor in whole_packs:
            raw_name = flavor.get("name", "")
            name = self.format_name(raw_name)
            quantity = int(flavor.get("stock", 0))
            link = flavor.get("link")

            display_quantity = "3+" if quantity > 3 else str(quantity)

            if link:
                message += f"[{name}]({link}) {display_quantity}\n"
            else:
                message += f"•{name} {display_quantity}\n"

        # Вскрытые
        if loose_packs:
            message += "\n---\n**Вскрытые вкусы:**\n"

            for flavor in loose_packs:
                raw_name = flavor.get("name", "")
                name = self.format_name(raw_name)
                raw_quantity = flavor.get("stock", 0)
                quantity = int((raw_quantity-5) // 25 * 25)
                link = flavor.get("link")

                # ФИЛЬТР
                if quantity < 30:
                    continue
                if link:
                    message += f"[{name}]({link}) {quantity}г\n"
                else:
                    message += f"•{name} {quantity}г\n"

        return message
    
    
    async def _publish_assortment2(self, update=None, context=None):
        try:
            # Загружаем финальный ассортимент
            with open("data/finalAssortment.json", "r", encoding="utf-8") as f:
                final_assortment = json.load(f)

            print(f"📤 Публикую ассортимент: {len(final_assortment)} брендов")

            main_message_id = await self._clear_forum_except_oldest()
            if not main_message_id:
                raise RuntimeError("Не найдено главное сообщение ассортимента")

            main_message_id = await self._ensure_editable_main_message(main_message_id)
            brand_links = {}
            failed_brands = []

            for brand_name, brand_data in final_assortment.items():

                whole_packs = brand_data.get("whole_packs", {}).get("flavour", [])
                loose_packs = brand_data.get("loose_packs", {}).get("flavour", [])

                if whole_packs or loose_packs:
                    message = self._format_brand_message2(
                        brand_name,
                        whole_packs,
                        loose_packs
                    )

                    try:
                        sent_message = await self.telegram_client.send_message(
                            chat_id=int(self.config['forum_chat_id']),
                            message=message,
                            thread_id=self.config['forum_thread_id']
                        )

                      
                        
                        message_link = await self.telegram_client.export_message_link(
                            chat_id=int(self.config['forum_chat_id']),
                            message_id=sent_message.id,
                        )
                        brand_links[brand_name] = message_link
                        
                        
                        
                        
                        

                        import asyncio
                        await asyncio.sleep(4)

                    except Exception as forum_error:
                        print(f"❌ Ошибка отправки: {forum_error}")
                        failed_brands.append(brand_name)

            if not brand_links:
                raise RuntimeError("Не опубликовано ни одного бренда")

            await self._update_main_message_with_links(main_message_id, brand_links)

            if failed_brands:
                raise RuntimeError(
                    "Не опубликованы бренды: " + ", ".join(failed_brands)
                )

            print("🎉 Публикация завершена!")

        except Exception as e:
            print(f"❌ Ошибка публикации ассортимента: {e}")
            raise e

    async def _ensure_editable_main_message(self, main_message_id: int) -> int:
        """Заменяет чужое оглавление сообщением текущей Telethon-сессии."""
        main_message = await self.telegram_client.get_message(
            chat_id=int(self.config['forum_chat_id']),
            message_id=main_message_id,
        )
        if not main_message:
            raise RuntimeError(f"Не удалось получить главное сообщение ID {main_message_id}")

        if main_message.out:
            return main_message_id

        clean_text = re.sub(
            r'\[([^\]]+)\]\([^)]+\)',
            r'\1',
            main_message.text or "▪️ЦЕНЫ И АССОРТИМЕНТ▪️",
        )
        replacement = await self.telegram_client.send_message(
            chat_id=int(self.config['forum_chat_id']),
            message=clean_text,
            thread_id=self.config['forum_thread_id'],
        )
        await self.telegram_client.delete_message(
            chat_id=int(self.config['forum_chat_id']),
            message_id=main_message_id,
        )
        print(
            f"♻️ Чужое главное сообщение {main_message_id} заменено "
            f"на управляемое {replacement.id}"
        )
        return replacement.id
    
        
        
        
        
        
        
        
        
    
    
    
    def _format_inventory_message(self, brand_name, whole_packs, loose_packs):
        """Форматирование сообщения для инвентаря - только целые пачки"""
        # Заголовок с квадратиками по бокам и жирным названием бренда заглавными буквами
        message = f"▪️{brand_name.upper()}▪️\n\n"
        
        # Показываем только целые пачки
        total_quantity = 0
        for flavor in whole_packs:
            name = flavor.get("name", "")
            quantity = int(flavor.get("stock", 0))
            total_quantity += quantity
            
            # Показываем точное количество
            message += f"{name} {quantity}\n"
        
        # Добавляем суммарное количество в конце
        if total_quantity > 0:
            message += f"\nВсего: {total_quantity} шт"
        
        return message
    
    async def _clear_forum_except_oldest(self):
  #"""Очищает форум, оставляя главное сообщение и 8 следующих фотографий"""
        try:
        # Получаем все сообщения в форуме
            messages = []
            async for message in self.telegram_client.iter_messages(
                int(self.config['forum_chat_id']),
                reply_to=self.config['forum_thread_id'],
                limit=None
            ):
                messages.append(message)

        # Сортируем от старых к новым
            messages.sort(key=lambda m: m.date)

            for i, message in enumerate(messages):
                text_preview = message.text[:50] if message.text else "Нет текста"
                print(f"   {i}: ID {message.id} | Дата: {message.date} | Текст: {text_preview}...")

            if len(messages) <= 1:
                print("✅ В форуме только одно сообщение, очистка не нужна")
                return None

        # Находим оглавление по стабильному заголовку, а не по возрасту:
        # после замены сообщения старейшим текстом может оказаться подпись фото.
            main_messages = [
                m for m in messages
                if m.text and "ЦЕНЫ И АССОРТИМЕНТ" in m.text.upper()
            ]

            if not main_messages:
                main_messages = [m for m in messages if m.text and len(m.text) > 10]

            if not main_messages:
                print("❌ Не найдено главное сообщение с текстом!")
                return None

            main_message = min(main_messages, key=lambda m: m.date)

        # Постоянная галерея состоит из семи старейших медиа-сообщений.
        # Сохраняем её независимо от положения оглавления в теме.
            media_messages = [m for m in messages if m.media]
            preserved_messages = [main_message, *media_messages[:7]]
            preserved_ids = {m.id for m in preserved_messages}
            preserved_ids.add(int(self.config['forum_thread_id']))

            print(f"🛡️ Сохраняем {len(preserved_ids)} сообщений:")
            for message in preserved_messages:
                print(f"   ID {message.id}")

        # Удаляем остальные сообщения
            deleted_count = 0

            for message in messages:
                if message.id in preserved_ids:
                    continue

                try:
                    await self.telegram_client.delete_message(
                        chat_id=int(self.config['forum_chat_id']),
                        message_id=message.id
                    )
                    deleted_count += 1
                    print(f"🗑️ Удалено сообщение ID {message.id}")

                except Exception as e:
                    print(f"❌ Не удалось удалить сообщение ID {message.id}: {e}")

            print(f"✅ Очистка завершена! Удалено {deleted_count}, сохранено {len(preserved_ids)} сообщений")

            return main_message.id

        except Exception as e:
            logger.exception("❌ Ошибка очистки форума: %s", e)
            raise
    
    async def _update_main_message_with_links(self, main_message_id, brand_links):
        """Обновляет главное сообщение, добавляя корректные гиперссылки к брендам"""
        try:
            import re

            main_message = await self.telegram_client.get_message(
                chat_id=int(self.config['forum_chat_id']),
                message_id=main_message_id
            )

            if not main_message:
                print(f"❌ Не удалось получить главное сообщение ID {main_message_id}")
                return

            current_text = main_message.text or ""

        # Убираем старые гиперссылки, оставляя текст
            updated_text = re.sub(
                r'\[([^\]]+)\]\([^)]+\)',
                r'\1',
                current_text
            )

        # Убираем старое форматирование жирным
            updated_text = updated_text.replace("**", "")

        # Сортируем бренды от длинных названий к коротким
            sorted_brands = sorted(
                brand_links.items(),
                key=lambda x: len(x[0]),
                reverse=True
            )

        # Создаём единый шаблон для всех брендов
            pattern = re.compile(
                "|".join(re.escape(name) for name, link in sorted_brands),
                re.IGNORECASE
            )

        # Словарь для быстрого получения ссылки
            links = {name.lower(): link for name, link in sorted_brands}

        # Заменяем названия одним проходом
            def replace_brand(match):
                brand_name = match.group(0)
                link = links[brand_name.lower()]

                print(f"🔗 Добавлена ссылка: {brand_name}")

                return f"[{brand_name}]({link})"

            updated_text = pattern.sub(replace_brand, updated_text)
            updated_text = '**' + updated_text.strip() + '**'

        # Отправляем обновлённое сообщение
            await self.telegram_client.edit_message(
                chat_id=int(self.config['forum_chat_id']),
                message_id=main_message_id,
                text=updated_text
            )

            print("✅ Главное сообщение обновлено с гиперссылками!")

        except Exception as e:
            logger.exception("❌ Ошибка обновления главного сообщения: %s", e)
            raise
    
    
            
            
            
            
    async def _update_assortment2(self):
        """Обновляет существующие брендовые посты, сопоставляя их по заголовку.

        Позиционное сопоставление здесь недопустимо: в теме перед ассортиментом
        находятся медиа-сообщения. Если считать их брендами, Telegram пытается
        записать длинный текст в подпись фото (лимит 1024), после чего все
        последующие бренды сдвигаются, а ссылки оглавления ведут не туда.
        """
        print("🔄 Обновляю ассортимент...")

        with open("data/finalAssortment.json", "r", encoding="utf-8") as f:
            assortment_data = json.load(f)

        messages = []
        async for message in self.telegram_client.iter_messages(
            int(self.config['forum_chat_id']),
            reply_to=self.config['forum_thread_id'],
            limit=None,
        ):
            messages.append(message)

        main_messages = [
            message for message in messages
            if message.text and "ЦЕНЫ И АССОРТИМЕНТ" in message.text.upper()
        ]
        if not main_messages:
            raise RuntimeError("Не найдено оглавление ассортимента")
        main_message = min(main_messages, key=lambda message: message.date)

        expected_names = {
            self._normalize_brand_heading(brand_name): brand_name
            for brand_name in assortment_data
        }
        brand_messages = {}
        duplicate_messages = []

        for message in sorted(messages, key=lambda item: (item.date, item.id)):
            # Корень темы, оглавление и сообщения с фотографиями не являются
            # брендовыми постами и никогда не должны редактироваться апдейтом.
            if (
                message.id in {int(self.config['forum_thread_id']), main_message.id}
                or message.media
                or not message.text
            ):
                continue

            brand_name = expected_names.get(
                self._normalize_brand_heading(message.text.splitlines()[0])
            )
            if not brand_name:
                continue
            if brand_name in brand_messages:
                duplicate_messages.append(message)
            else:
                brand_messages[brand_name] = message

        brand_links = {}
        inactive_messages = []
        failures = []

        for brand_name, brand_data in assortment_data.items():
            whole_packs = brand_data.get("whole_packs", {}).get("flavour", [])
            loose_packs = brand_data.get("loose_packs", {}).get("flavour", [])
            existing_message = brand_messages.get(brand_name)

            if not whole_packs and not loose_packs:
                if existing_message:
                    inactive_messages.append(existing_message)
                continue

            new_text = self._format_brand_message2(
                brand_name,
                whole_packs,
                loose_packs,
            )
            if len(new_text) > 4096:
                failures.append(f"{brand_name}: сообщение длиннее 4096 символов")
                continue

            try:
                if existing_message:
                    try:
                        modified = await self.telegram_client.edit_message(
                            chat_id=int(self.config['forum_chat_id']),
                            message_id=existing_message.id,
                            text=new_text,
                        )
                        if modified:
                            print(f"✅ {brand_name} обновлён (ID {existing_message.id})")
                        else:
                            print(f"ℹ️ {brand_name} без изменений (ID {existing_message.id})")
                    except Exception as edit_error:
                        if "not modified" not in str(edit_error).lower():
                            raise
                        print(f"ℹ️ {brand_name} без изменений (ID {existing_message.id})")
                    message_id = existing_message.id
                else:
                    sent_message = await self.telegram_client.send_message(
                        chat_id=int(self.config['forum_chat_id']),
                        message=new_text,
                        thread_id=self.config['forum_thread_id'],
                    )
                    message_id = sent_message.id
                    print(f"➕ {brand_name} создан (ID {message_id})")

                brand_links[brand_name] = await self.telegram_client.export_message_link(
                    chat_id=int(self.config['forum_chat_id']),
                    message_id=message_id,
                )
            except Exception as error:
                logger.exception("Не удалось обновить бренд %s", brand_name)
                failures.append(f"{brand_name}: {error}")

        if failures:
            raise RuntimeError("; ".join(failures))

        # Сначала гарантируем, что все посты и ссылки готовы. Только после этого
        # меняем оглавление и удаляем устаревшие/дублирующиеся сообщения.
        await self._update_main_message_with_links(main_message.id, brand_links)

        cleanup_messages = inactive_messages + duplicate_messages
        for message in cleanup_messages:
            await self.telegram_client.delete_message(
                chat_id=int(self.config['forum_chat_id']),
                message_id=message.id,
            )
            print(f"🗑️ Удалён устаревший брендовый пост ID {message.id}")

        print(
            f"✅ Ассортимент обновлён: брендов={len(brand_links)}, "
            f"удалено={len(cleanup_messages)}"
        )

    @staticmethod
    def _normalize_brand_heading(value: str) -> str:
        """Нормализует первую строку брендового поста для точного сопоставления."""
        heading = value.splitlines()[0] if value else ""
        for marker in ("▪️", "▪", "**", "__", "`"):
            heading = heading.replace(marker, "")
        return " ".join(heading.split()).casefold()

    async def refresh_assortment_after_stock_change(self):
        """Последовательно обновляет данные и посты, исключая параллельный publish."""
        async with self.publish_lock:
            prepared = await self._prepare_assortment2()
            if not prepared:
                raise RuntimeError("Не удалось подготовить ассортимент")
            await self._update_assortment2()
            
            
            
            
            
            
            
            
            
            
            
            
    
    async def start_auto_publish(self):
        """Запуск автоматической публикации ассортимента"""
        if self.auto_publish_running:
            logger.warning("Автопубликация уже запущена")
            return
        
        self.auto_publish_running = True
        logger.info("🕐 Автопубликация ассортимента запущена (12:00 UTC+7)")
        print("🕐 Автопубликация ассортимента запущена (12:00 UTC+7)")
        
        # Запускаем фоновую задачу
        asyncio.create_task(self._auto_publish_loop())
    
    async def _auto_publish_loop(self):
        """Фоновый цикл автопубликации ассортимента"""
        while self.auto_publish_running:
            try:
                # Получаем текущее время в UTC+7 (Дананг)
                from datetime import timedelta
                now_utc7 = datetime.utcnow() + timedelta(hours=7)
                current_time = now_utc7.time()
                
                # Проверяем: сейчас 12:00?
                if current_time.hour == 12 and current_time.minute == 0:
                    print(f"🕐 [{now_utc7.strftime('%Y-%m-%d %H:%M')}] Автоматическая публикация ассортимента...")
                    
                    await self._auto_publish_assortment()
                    # Ждём 60 секунд чтобы не запустить дважды
                    await asyncio.sleep(60)
                
                # Ждём 60 секунд до следующей проверки
                await asyncio.sleep(60)
                
            except Exception as e:
                logger.error(f"❌ Ошибка в автопубликации: {e}")
                print(f"❌ Ошибка в автопубликации: {e}")
                await asyncio.sleep(60)
    
    async def _auto_publish_assortment(self):
        """Автоматическая публикация ассортимента"""
        try:
            async with self.publish_lock:
                # Подготавливаем ассортимент
                final_assortment = await self._prepare_assortment2()
                if not final_assortment:
                    return

                # Публикуем ассортимент
                await self._publish_assortment2(None, None)

            print("✅ [AUTO] Автопубликация завершена")

        except Exception as e:
            logger.error(f"❌ Ошибка автопубликации ассортимента: {e}")
            print(f"❌ Ошибка автопубликации ассортимента: {e}")

