from urllib import request

import ccxt
import pandas as pd
import time
from datetime import datetime, timedelta
import logging
import flask
from flask import Flask, render_template, jsonify

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler("volume_scanner_web.log"),
        logging.StreamHandler()
    ]
)


class CryptoVolumeScanner:
    """
    Сканер для отслеживания и сортировки криптовалют по изменению объема торгов.
    Выявляет монеты с наибольшим ростом объема за указанный период.
    """

    def __init__(self, exchange_id='binance', base_currencies=['USDT'], min_volume_usd=100000):
        """
        Инициализация сканера объемов.

        Параметры:
        exchange_id (str): ID биржи для использования (по умолчанию 'binance')
        base_currencies (list): Список базовых валют для отслеживания (по умолчанию ['USDT'])
        min_volume_usd (float): Минимальный объем в USD для включения монеты (фильтр ликвидности)
        """
        self.exchange_id = exchange_id
        self.base_currencies = base_currencies
        self.min_volume_usd = min_volume_usd

        # Инициализация биржи
        self.exchange = getattr(ccxt, exchange_id)({
            'enableRateLimit': True,  # Важно для соблюдения ограничений API
        })

        # Данные о предыдущих объемах для сравнения
        self.previous_volumes = {}
        # Последние результаты сканирования
        self.last_scan_results = None
        self.last_scan_time = None

        logging.info(f"Инициализирован сканер объемов для биржи {exchange_id}")

    def get_tickers(self):
        """Получение данных обо всех торговых парах"""
        try:
            tickers = self.exchange.fetch_tickers()
            logging.info(f"Получены данные по {len(tickers)} торговым парам")
            return tickers
        except Exception as e:
            logging.error(f"Ошибка при получении тикеров: {e}")
            return {}

    def filter_symbols(self, tickers):
        """
        Фильтрация торговых пар по базовой валюте и минимальному объему
        """
        filtered_tickers = {}

        for symbol, ticker in tickers.items():
            # Проверяем, что символ содержит одну из базовых валют
            if any(base in symbol for base in self.base_currencies):
                # Проверяем минимальный объем
                if ticker['quoteVolume'] and ticker['quoteVolume'] >= self.min_volume_usd:
                    filtered_tickers[symbol] = ticker

        logging.info(f"Отфильтровано {len(filtered_tickers)} пар с минимальным объемом {self.min_volume_usd} USD")
        return filtered_tickers

    def calculate_volume_change(self, current_tickers):
        """
        Расчет изменения объема для каждой монеты
        """
        volume_changes = []

        for symbol, ticker in current_tickers.items():
            current_volume = ticker['quoteVolume']

            # Если есть предыдущие данные для этого символа
            if symbol in self.previous_volumes:
                previous_volume = self.previous_volumes[symbol]

                # Расчет процентного изменения объема
                if previous_volume > 0:
                    volume_change_percent = ((current_volume - previous_volume) / previous_volume) * 100
                else:
                    volume_change_percent = 0

                # Добавляем данные в список
                volume_changes.append({
                    'symbol': symbol,
                    'current_volume': current_volume,
                    'previous_volume': previous_volume,
                    'volume_change_percent': volume_change_percent,
                    'price': ticker['last'],
                    'price_change_percent': ticker['percentage'] if 'percentage' in ticker else 0
                })

        logging.info(f"Рассчитано изменение объема для {len(volume_changes)} монет")
        return volume_changes

    def update_previous_volumes(self, tickers):
        """
        Обновление предыдущих объемов для будущего сравнения
        """
        for symbol, ticker in tickers.items():
            self.previous_volumes[symbol] = ticker['quoteVolume']

        logging.info(f"Обновлены предыдущие объемы для {len(tickers)} монет")

    def sort_by_volume_increase(self, volume_changes, limit=20):
        """
        Сортировка монет по увеличению объема
        """
        # Создаем DataFrame для удобства работы с данными
        df = pd.DataFrame(volume_changes)

        # Сортируем по проценту изменения объема (по убыванию)
        df_sorted = df.sort_values('volume_change_percent', ascending=False)

        # Возвращаем только top N монет
        return df_sorted.head(limit)

    def perform_scan(self, top_n=20):
        """
        Выполняет однократное сканирование и возвращает результаты
        """
        current_time = datetime.now()
        logging.info(f"Выполнение сканирования в {current_time.strftime('%Y-%m-%d %H:%M:%S')}")

        # Получаем текущие данные
        tickers = self.get_tickers()
        filtered_tickers = self.filter_symbols(tickers)

        # Если у нас уже есть предыдущие данные
        if self.previous_volumes:
            # Рассчитываем изменение объема
            volume_changes = self.calculate_volume_change(filtered_tickers)

            # Сортируем результаты
            top_volume_increases = self.sort_by_volume_increase(volume_changes, top_n)

            # Сохраняем результаты
            self.last_scan_results = top_volume_increases
            self.last_scan_time = current_time

            # Обновляем предыдущие объемы
            self.update_previous_volumes(filtered_tickers)

            return top_volume_increases, current_time
        else:
            # Первый запуск - просто собираем начальные данные
            logging.info("Первый запуск. Собраны начальные данные об объемах.")
            self.update_previous_volumes(filtered_tickers)
            return pd.DataFrame(), current_time

    def get_last_results(self):
        """
        Возвращает последние результаты сканирования
        """
        return self.last_scan_results, self.last_scan_time


# Создаем Flask приложение
app = Flask(__name__)

# Создаем сканер для MEXC с минимальным объемом $500,000
scanner = CryptoVolumeScanner(
    exchange_id='mexc',
    base_currencies=['USDT', 'MX', 'BTC'],
    min_volume_usd=500000
)


@app.route('/')
def index():
    """Главная страница"""
    return render_template('index.html')


@app.route('/scan')
def scan():
    """API для запуска сканирования"""
    # Получаем параметры из запроса
    top_n = int(request.args.get('top', 20))

    # Выполняем сканирование
    results, scan_time = scanner.perform_scan(top_n=top_n)

    # Если это первый запуск
    if results.empty:
        return jsonify({
            'status': 'first_run',
            'message': 'Собраны начальные данные. Выполните сканирование еще раз через минуту.',
            'time': scan_time.strftime('%Y-%m-%d %H:%M:%S')
        })

    # Преобразуем результаты в список словарей для JSON
    results_list = results.to_dict('records')

    return jsonify({
        'status': 'success',
        'data': results_list,
        'time': scan_time.strftime('%Y-%m-%d %H:%M:%S')
    })


@app.route('/results')
def results():
    """API для получения последних результатов"""
    results, scan_time = scanner.get_last_results()

    if results is None or scan_time is None:
        return jsonify({
            'status': 'no_data',
            'message': 'Нет данных. Выполните сканирование.'
        })

    # Преобразуем результаты в список словарей для JSON
    results_list = results.to_dict('records')

    return jsonify({
        'status': 'success',
        'data': results_list,
        'time': scan_time.strftime('%Y-%m-%d %H:%M:%S')
    })


# HTML шаблон
@app.route('/templates/index.html')
def get_index_template():
    return """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Сканер объемов криптовалют</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0-alpha1/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        body {
            padding-top: 20px;
            background-color: #f5f5f5;
        }
        .positive {
            color: green;
            font-weight: bold;
        }
        .negative {
            color: red;
            font-weight: bold;
        }
        .scan-time {
            font-size: 0.9rem;
            color: #666;
        }
        .spinner-border {
            width: 1.5rem;
            height: 1.5rem;
            margin-right: 0.5rem;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1 class="text-center mb-4">Сканер объемов криптовалют</h1>

        <div class="row mb-4">
            <div class="col-md-6 offset-md-3">
                <div class="card">
                    <div class="card-body">
                        <h5 class="card-title">Настройки сканирования</h5>
                        <div class="mb-3">
                            <label for="topSelect" class="form-label">Количество монет в топе:</label>
                            <select class="form-select" id="topSelect">
                                <option value="10">10</option>
                                <option value="20" selected>20</option>
                                <option value="50">50</option>
                                <option value="100">100</option>
                            </select>
                        </div>
                        <button id="scanButton" class="btn btn-primary w-100">
                            <span id="scanSpinner" class="spinner-border spinner-border-sm d-none" role="status" aria-hidden="true"></span>
                            Запустить сканирование
                        </button>
                    </div>
                </div>
            </div>
        </div>

        <div class="card mb-4">
            <div class="card-header d-flex justify-content-between align-items-center">
                <h5 class="mb-0">Результаты сканирования</h5>
                <span id="scanTime" class="scan-time">Нет данных</span>
            </div>
            <div class="card-body">
                <div id="resultsPlaceholder" class="text-center py-4">
                    <p class="text-muted">Запустите сканирование, чтобы увидеть результаты</p>
                </div>
                <div id="resultsContainer" class="table-responsive d-none">
                    <table class="table table-striped table-hover">
                        <thead>
                            <tr>
                                <th>Символ</th>
                                <th>Текущая цена</th>
                                <th>Изменение цены</th>
                                <th>Текущий объем</th>
                                <th>Предыдущий объем</th>
                                <th>Изменение объема</th>
                            </tr>
                        </thead>
                        <tbody id="resultsTable">
                            <!-- Результаты будут здесь -->
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    </div>

    <script>
        document.addEventListener('DOMContentLoaded', function() {
            const scanButton = document.getElementById('scanButton');
            const scanSpinner = document.getElementById('scanSpinner');
            const resultsTable = document.getElementById('resultsTable');
            const resultsContainer = document.getElementById('resultsContainer');
            const resultsPlaceholder = document.getElementById('resultsPlaceholder');
            const scanTime = document.getElementById('scanTime');
            const topSelect = document.getElementById('topSelect');

            // Загружаем последние результаты при загрузке страницы
            fetchResults();

            // Обработчик кнопки сканирования
            scanButton.addEventListener('click', function() {
                // Показываем спиннер
                scanSpinner.classList.remove('d-none');
                scanButton.disabled = true;

                // Запускаем сканирование
                const topN = topSelect.value;
                fetch(`/scan?top=${topN}`)
                    .then(response => response.json())
                    .then(data => {
                        if (data.status === 'first_run') {
                            // Первый запуск
                            alert(data.message);
                        } else if (data.status === 'success') {
                            // Обновляем результаты
                            updateResults(data);
                        }
                    })
                    .catch(error => {
                        console.error('Ошибка при сканировании:', error);
                        alert('Произошла ошибка при сканировании. Проверьте консоль для подробностей.');
                    })
                    .finally(() => {
                        // Скрываем спиннер
                        scanSpinner.classList.add('d-none');
                        scanButton.disabled = false;
                    });
            });

            // Функция для получения последних результатов
            function fetchResults() {
                fetch('/results')
                    .then(response => response.json())
                    .then(data => {
                        if (data.status === 'success') {
                            updateResults(data);
                        }
                    })
                    .catch(error => {
                        console.error('Ошибка при получении результатов:', error);
                    });
            }

            // Функция обновления результатов на странице
            function updateResults(data) {
                // Очищаем таблицу
                resultsTable.innerHTML = '';

                // Показываем таблицу, скрываем плейсхолдер
                resultsContainer.classList.remove('d-none');
                resultsPlaceholder.classList.add('d-none');

                // Обновляем время сканирования
                scanTime.textContent = `Последнее сканирование: ${data.time}`;

                // Добавляем строки с результатами
                data.data.forEach(item => {
                    const row = document.createElement('tr');

                    // Форматируем данные
                    const volumeChangeClass = item.volume_change_percent > 0 ? 'positive' : 'negative';
                    const priceChangeClass = item.price_change_percent > 0 ? 'positive' : 'negative';

                    row.innerHTML = `
                        <td>${item.symbol}</td>
                        <td>$${formatNumber(item.price, 8)}</td>
                        <td class="${priceChangeClass}">${formatPercent(item.price_change_percent)}</td>
                        <td>$${formatNumber(item.current_volume)}</td>
                        <td>$${formatNumber(item.previous_volume)}</td>
                        <td class="${volumeChangeClass}">${formatPercent(item.volume_change_percent)}</td>
                    `;

                    resultsTable.appendChild(row);
                });
            }

            // Вспомогательная функция для форматирования чисел
            function formatNumber(value, decimals = 0) {
                return parseFloat(value).toLocaleString('ru-RU', {
                    minimumFractionDigits: decimals,
                    maximumFractionDigits: decimals
                });
            }

            // Вспомогательная функция для форматирования процентов
            function formatPercent(value) {
                const sign = value > 0 ? '+' : '';
                return `${sign}${parseFloat(value).toFixed(2)}%`;
            }
        });
    </script>
</body>
</html>
    """


if __name__ == "__main__":
    # Запускаем веб-сервер
    app.run(debug=True, host='0.0.0.0', port=5000)