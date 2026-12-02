#include "core/thread_pool.h"
#include "core/timer.h"
#include "core/log.h"
#include <atomic>
#include <cassert>
#include <iostream>
int main() {
    {
        td::ThreadPool pool(4, 8);
        std::atomic<int> done{0};
        for (int i = 0; i < 100; ++i)
            while (!pool.submit([&done] { ++done; })) std::this_thread::yield();
        pool.shutdown();
        assert(done == 100);
    }
    {
        // 背压验证：先占满 worker 再填满队列，submit 必须确定性地返回 false
        td::ThreadPool pool(4, 8);
        std::atomic<bool> release{false};
        std::atomic<int> started{0};
        auto blocking = [&] {
            ++started;
            while (!release.load()) std::this_thread::yield();
        };
        for (int i = 0; i < 4; ++i) assert(pool.submit(blocking));   // 占满 4 个 worker
        while (started.load() < 4) std::this_thread::yield();
        for (int i = 0; i < 8; ++i) assert(pool.submit([] {}));      // 填满队列（容量 8）
        assert(!pool.submit([] {}));                                 // 队列满 -> 背压
        release.store(true);
        pool.shutdown();
    }
    {
        td::TimerManager tm;
        std::vector<int> order;
        auto t2 = tm.add(std::chrono::milliseconds(30), [&] { order.push_back(2); });
        tm.add(std::chrono::milliseconds(10), [&] { order.push_back(1); });
        auto t3 = tm.add(std::chrono::milliseconds(20), [&] { order.push_back(3); });
        assert(tm.ms_until_next().has_value() && *tm.ms_until_next() <= 10);
        tm.cancel(t3);
        tm.reset(t2, std::chrono::milliseconds(20));
        std::this_thread::sleep_for(std::chrono::milliseconds(60));
        assert(tm.tick() == 2);
        assert((order == std::vector<int>{1, 2}));
        assert(tm.size() == 0);
    }
    {
        auto& log = td::Logger::instance();
        assert(log.init("/tmp/tdlog", false));
        LOG_INFO("sync hello %d", 42);
        log.shutdown();
        assert(log.init("/tmp/tdlog", true));
        for (int i = 0; i < 1000; ++i) LOG_INFO("async line %d", i);
        log.shutdown();
    }
    std::cout << "ALL CORE SMOKE TESTS PASSED" << std::endl;
}
