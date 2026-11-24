#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "locator/locator_config.hpp"
#include "locator/payload_builder.hpp"
#include "shared_types.hpp"

namespace radar::locator {

// Bounded, in-memory packet queue used by the per-client writer thread.
// Latest-wins: when full, the oldest queued packet(s) are dropped so a slow
// client always advances toward the freshest result. A slow client is never
// disconnected (freshness over completeness; bounded memory).
class ClientQueue {
  public:
    explicit ClientQueue(std::size_t capacity);

    // Push a packet onto the queue, dropping the oldest entry first if full.
    // Returns false ONLY when the queue is closed (the session is shutting down).
    [[nodiscard]] auto try_push(std::vector<std::uint8_t> packet) -> bool;

    // Block until a packet is available or the queue is closed.
    // Returns nullopt iff the queue has been closed and is drained.
    [[nodiscard]] auto wait_pop() -> std::optional<std::vector<std::uint8_t>>;

    // Wake any waiter and reject further pushes. Idempotent.
    void close();

    [[nodiscard]] auto is_closed() const -> bool;

  private:
    mutable std::mutex mutex_{};
    std::condition_variable not_empty_{};
    std::deque<std::vector<std::uint8_t>> queue_{};
    std::size_t capacity_;
    bool closed_ = false;
};

// One connected locator client: owns its socket, writer thread, reader thread,
// and outbound queue. Removed from the server's roster once both threads exit.
class ClientSession {
  public:
    ClientSession(
        int socket_fd,
        std::string peer_name,
        std::size_t queue_capacity,
        std::uint32_t max_payload_bytes
    );

    ~ClientSession();

    ClientSession(const ClientSession&) = delete;
    auto operator=(const ClientSession&) -> ClientSession& = delete;
    ClientSession(ClientSession&&) = delete;
    auto operator=(ClientSession&&) -> ClientSession& = delete;

    // Start writer/reader threads. The shared `vlc` slot is notified whenever
    // an inbound packet carrying a finite `vlc` field arrives; the companion
    // timestamp slot records when, so the server can expire stale speeds.
    void start(std::atomic<double>& shared_vlc_slot, std::atomic<std::int64_t>& shared_vlc_at_ns);

    // Enqueue one outbound packet. Never disconnects a slow client: a full queue
    // drops its oldest entry (latest-wins). A no-op once the session has stopped.
    void enqueue(std::vector<std::uint8_t> packet);

    // Initiate teardown of this client (idempotent): closes the queue and
    // shuts the socket so writer/reader threads can exit promptly.
    void request_stop();

    // Join writer/reader threads and release the socket. Must be called from a
    // thread other than this session's writer or reader.
    void join();

    [[nodiscard]] auto has_exited() const -> bool;

    [[nodiscard]] auto peer_name() const -> const std::string&;

  private:
    void writer_loop();
    void reader_loop(std::atomic<double>& shared_vlc_slot, std::atomic<std::int64_t>& shared_vlc_at_ns);

    int socket_fd_;
    std::string peer_name_;
    ClientQueue queue_;
    std::uint32_t max_payload_bytes_;
    std::atomic<bool> stop_requested_{false};
    std::atomic<bool> exited_{false};
    // Counts how many of the two loops (reader, writer) have finished. The
    // second one to finish flips `exited_`, so a writer-only death is reapable.
    std::atomic<unsigned int> loops_finished_{0};
    std::thread writer_thread_{};
    std::thread reader_thread_{};
};

// Multi-client TCP locator server.
//
// Design contract:
//   * Threading: one acceptor thread + two threads per connected client. The
//     producer (data_processor) calls publish() synchronously; that call is
//     non-blocking and never throws for typical operation.
//   * Back-pressure: each client has its own bounded outbound queue. A client
//     too slow to drain is never disconnected; its queue drops the oldest
//     packet(s) (latest-wins) so it keeps the freshest data. Clients are isolated.
//   * Latest-snapshot: the most recently published packet is cached and sent
//     to every newly connected client before any new packets are forwarded.
//   * Lifetime: `start()` may throw on listen failure. `stop()` is idempotent
//     and is also invoked from the destructor.
class TcpServer {
  public:
    explicit TcpServer(LocatorServerConfig config);

    ~TcpServer();

    TcpServer(const TcpServer&) = delete;
    auto operator=(const TcpServer&) -> TcpServer& = delete;
    TcpServer(TcpServer&&) = delete;
    auto operator=(TcpServer&&) -> TcpServer& = delete;

    // Bind the listening socket and start the acceptor thread.
    // Throws std::runtime_error on socket(), bind() or listen() failure.
    void start();

    // Tear down all clients and the acceptor. Idempotent.
    void stop();

    [[nodiscard]] auto is_running() const -> bool;

    // Build and broadcast one locator packet derived from a GPR result
    // collection. Never blocks for I/O. Filter parameters are supplied by the
    // caller so the builder remains state-free.
    void publish(const ipc::ResultCollection& collection, const FilterParams& filter);

    // Most recent `vlc` value received from any connected client, or nullopt
    // if no client has ever submitted one since startup. Lock-free.
    [[nodiscard]] auto latest_socket_speed() const -> std::optional<double>;

  private:
    void acceptor_loop();
    void enroll_client(std::unique_ptr<ClientSession> session);
    void broadcast_packet(const std::vector<std::uint8_t>& packet);
    void reap_finished_clients();
    // Best-effort reap from the publish path: acquires clients_mutex_ via try-lock
    // (skips if contended) and joins exited sessions outside the lock. Keeps
    // clients_ bounded even when no new connections arrive to trigger a reap.
    void try_reap_finished_clients();
    void cache_latest_packet(std::vector<std::uint8_t> packet);
    [[nodiscard]] auto latest_packet_copy() const -> std::optional<std::vector<std::uint8_t>>;

    LocatorServerConfig config_;
    std::atomic<bool> running_{false};
    int listen_fd_ = -1;
    std::thread acceptor_thread_{};

    mutable std::mutex clients_mutex_{};
    std::vector<std::unique_ptr<ClientSession>> clients_{};

    mutable std::mutex latest_packet_mutex_{};
    std::optional<std::vector<std::uint8_t>> latest_packet_{};

    // Sentinel of "no value yet" is NaN. Lock-free read from data_processor.
    std::atomic<double> latest_socket_speed_{};
    // Monotonic (steady_clock) nanoseconds at which latest_socket_speed_ was
    // last written; used to expire stale socket-fed speeds. 0 means "never set".
    std::atomic<std::int64_t> latest_socket_speed_at_ns_{0};
};

}  // namespace radar::locator
