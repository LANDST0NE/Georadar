#include "locator/tcp_server.hpp"

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>

#include <arpa/inet.h>
#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>

#include <nlohmann/json.hpp>

namespace radar::locator {
namespace {

using Json = nlohmann::json;

constexpr std::size_t kPacketHeaderSize = 8U;  // device_id u32 LE + payload_len u32 LE.

// Per-recv()/send() socket timeout. Bounds how long a wedged peer can stall a
// reader/writer loop and lets the reader re-check the stop flag periodically.
constexpr long kSocketTimeoutSeconds = 5;

// A socket-fed `vlc` speed older than this is considered stale and ignored, so
// a client that disconnects (or stops sending) cannot pin a fixed speed forever.
constexpr std::chrono::seconds kSocketSpeedStaleAfter{5};

// Best-effort full-write helper: loops over write() until everything is sent
// or an error occurs. Returns false on socket error or peer disconnect.
[[nodiscard]] auto write_all(int socket_fd, const std::uint8_t* data, std::size_t size) -> bool {
    std::size_t written = 0;
    while (written < size) {
        const auto chunk = ::send(
            socket_fd,
            data + written,
            size - written,
            MSG_NOSIGNAL
        );
        if (chunk < 0) {
            if (errno == EINTR) {
                continue;
            }
            // EAGAIN/EWOULDBLOCK here is a SO_SNDTIMEO send timeout: treat it as
            // fatal so a stalled peer tears the session down rather than wedging
            // the writer thread indefinitely.
            return false;
        }
        if (chunk == 0) {
            return false;
        }
        written += static_cast<std::size_t>(chunk);
    }
    return true;
}

// Best-effort exact-read helper. Returns false if the peer closed the socket,
// an unrecoverable error occurred, or stop was requested before all bytes were
// read. A SO_RCVTIMEO timeout (EAGAIN/EWOULDBLOCK) is not fatal: we re-check the
// stop flag and retry so a wedged peer cannot keep the reader thread alive.
[[nodiscard]] auto read_exact(
    int socket_fd,
    std::uint8_t* data,
    std::size_t size,
    const std::atomic<bool>& stop_requested
) -> bool {
    std::size_t consumed = 0;
    while (consumed < size) {
        if (stop_requested.load(std::memory_order_acquire)) {
            return false;
        }
        const auto chunk = ::recv(socket_fd, data + consumed, size - consumed, 0);
        if (chunk < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) {
                continue;  // Interrupted or recv timeout: re-check stop and retry.
            }
            return false;
        }
        if (chunk == 0) {
            return false;
        }
        consumed += static_cast<std::size_t>(chunk);
    }
    return true;
}

[[nodiscard]] auto decode_u32_little_endian(const std::uint8_t* bytes) -> std::uint32_t {
    return static_cast<std::uint32_t>(bytes[0])
        | (static_cast<std::uint32_t>(bytes[1]) << 8U)
        | (static_cast<std::uint32_t>(bytes[2]) << 16U)
        | (static_cast<std::uint32_t>(bytes[3]) << 24U);
}

[[nodiscard]] auto format_peer(const sockaddr_storage& addr) -> std::string {
    std::array<char, INET6_ADDRSTRLEN> host_buffer{};
    std::array<char, NI_MAXSERV> port_buffer{};
    const auto err = ::getnameinfo(
        reinterpret_cast<const sockaddr*>(&addr),
        sizeof(addr),
        host_buffer.data(),
        host_buffer.size(),
        port_buffer.data(),
        port_buffer.size(),
        NI_NUMERICHOST | NI_NUMERICSERV
    );
    if (err != 0) {
        return "unknown";
    }
    return std::string(host_buffer.data()) + ':' + port_buffer.data();
}

void apply_socket_keepalive(int socket_fd) {
    int yes = 1;
    (void)::setsockopt(socket_fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
    (void)::setsockopt(socket_fd, SOL_SOCKET, SO_KEEPALIVE, &yes, sizeof(yes));
    // Bound blocking recv()/send() so a wedged peer cannot stall a reader/writer
    // thread forever. recv() timeouts are retried (stop-aware); a send() timeout
    // is treated as a fatal write failure that tears the session down.
    timeval timeout{};
    timeout.tv_sec = kSocketTimeoutSeconds;
    timeout.tv_usec = 0;
    (void)::setsockopt(socket_fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout));
    (void)::setsockopt(socket_fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout));
}

void shutdown_and_close(int& socket_fd) {
    if (socket_fd < 0) {
        return;
    }
    (void)::shutdown(socket_fd, SHUT_RDWR);
    (void)::close(socket_fd);
    socket_fd = -1;
}

void log_warning(const std::string& message) {
    std::cerr << "locator: " << message << '\n';
}

}  // namespace

// ----- ClientQueue ----------------------------------------------------------

ClientQueue::ClientQueue(std::size_t capacity) : capacity_(std::max<std::size_t>(1U, capacity)) {}

auto ClientQueue::try_push(std::vector<std::uint8_t> packet) -> bool {
    {
        std::lock_guard<std::mutex> guard(mutex_);
        if (closed_) {
            return false;
        }
        // Latest-wins backpressure: never block or disconnect a slow client. When the
        // queue is full, drop the oldest queued packet(s) so the client always advances
        // toward the freshest result. Bounded memory; freshness over completeness.
        while (queue_.size() >= capacity_) {
            queue_.pop_front();
        }
        queue_.push_back(std::move(packet));
    }
    not_empty_.notify_one();
    return true;
}

auto ClientQueue::wait_pop() -> std::optional<std::vector<std::uint8_t>> {
    std::unique_lock<std::mutex> guard(mutex_);
    not_empty_.wait(guard, [this]() { return closed_ || !queue_.empty(); });
    if (queue_.empty()) {
        return std::nullopt;
    }
    auto packet = std::move(queue_.front());
    queue_.pop_front();
    return packet;
}

void ClientQueue::close() {
    {
        std::lock_guard<std::mutex> guard(mutex_);
        if (closed_) {
            return;
        }
        closed_ = true;
    }
    not_empty_.notify_all();
}

auto ClientQueue::is_closed() const -> bool {
    std::lock_guard<std::mutex> guard(mutex_);
    return closed_;
}

// ----- ClientSession --------------------------------------------------------

ClientSession::ClientSession(
    int socket_fd,
    std::string peer_name,
    std::size_t queue_capacity,
    std::uint32_t max_payload_bytes
)
    : socket_fd_(socket_fd),
      peer_name_(std::move(peer_name)),
      queue_(queue_capacity),
      max_payload_bytes_(max_payload_bytes) {}

ClientSession::~ClientSession() {
    request_stop();
    join();
    shutdown_and_close(socket_fd_);
}

void ClientSession::start(
    std::atomic<double>& shared_vlc_slot,
    std::atomic<std::int64_t>& shared_vlc_at_ns
) {
    writer_thread_ = std::thread([this]() { writer_loop(); });
    reader_thread_ = std::thread([this, &shared_vlc_slot, &shared_vlc_at_ns]() {
        reader_loop(shared_vlc_slot, shared_vlc_at_ns);
    });
}

void ClientSession::enqueue(std::vector<std::uint8_t> packet) {
    if (stop_requested_.load(std::memory_order_acquire)) {
        return;
    }
    // try_push only fails when the queue is closed (session already shutting down); a
    // full queue now drops its oldest entry instead of disconnecting a slow client.
    (void)queue_.try_push(std::move(packet));
}

void ClientSession::request_stop() {
    if (stop_requested_.exchange(true, std::memory_order_acq_rel)) {
        return;
    }
    queue_.close();
    // Wake any blocking recv() in the reader thread.
    if (socket_fd_ >= 0) {
        (void)::shutdown(socket_fd_, SHUT_RDWR);
    }
}

void ClientSession::join() {
    if (writer_thread_.joinable()) {
        writer_thread_.join();
    }
    if (reader_thread_.joinable()) {
        reader_thread_.join();
    }
}

auto ClientSession::has_exited() const -> bool {
    return exited_.load(std::memory_order_acquire);
}

auto ClientSession::peer_name() const -> const std::string& {
    return peer_name_;
}

void ClientSession::writer_loop() {
    while (!stop_requested_.load(std::memory_order_acquire)) {
        auto packet = queue_.wait_pop();
        if (!packet.has_value()) {
            break;
        }
        if (!write_all(socket_fd_, packet->data(), packet->size())) {
            break;
        }
    }
    request_stop();
    // Mark exited only once BOTH loops have finished; otherwise a writer-only
    // death (e.g. a send timeout while the reader still blocks on recv) would
    // never be reaped. request_stop() above shuts the socket so the reader's
    // recv() returns promptly.
    if (loops_finished_.fetch_add(1, std::memory_order_acq_rel) + 1U == 2U) {
        exited_.store(true, std::memory_order_release);
    }
}

void ClientSession::reader_loop(
    std::atomic<double>& shared_vlc_slot,
    std::atomic<std::int64_t>& shared_vlc_at_ns
) {
    std::array<std::uint8_t, kPacketHeaderSize> header_buffer{};
    std::vector<std::uint8_t> payload_buffer;

    while (!stop_requested_.load(std::memory_order_acquire)) {
        if (!read_exact(socket_fd_, header_buffer.data(), header_buffer.size(), stop_requested_)) {
            break;
        }
        const auto payload_len = decode_u32_little_endian(header_buffer.data() + 4U);
        if (payload_len > max_payload_bytes_) {
            log_warning(
                "closing client " + peer_name_ + " after payload size "
                + std::to_string(payload_len) + " exceeded the configured limit"
            );
            break;
        }

        payload_buffer.assign(payload_len, std::uint8_t{0});
        if (payload_len > 0U
            && !read_exact(socket_fd_, payload_buffer.data(), payload_len, stop_requested_)) {
            break;
        }

        try {
            const auto json = Json::parse(payload_buffer.begin(), payload_buffer.end());
            if (json.is_object()) {
                const auto found = json.find("vlc");
                if (found != json.end() && found->is_number()) {
                    const double value = found->get<double>();
                    if (std::isfinite(value)) {
                        // Stamp the value first, then the time, so a reader that
                        // observes a fresh timestamp also observes the matching value.
                        shared_vlc_slot.store(value, std::memory_order_release);
                        const auto now_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
                            std::chrono::steady_clock::now().time_since_epoch()
                        ).count();
                        shared_vlc_at_ns.store(now_ns, std::memory_order_release);
                    }
                }
            }
        } catch (const Json::parse_error& error) {
            log_warning(
                "ignoring malformed packet from " + peer_name_ + ": " + error.what()
            );
        }
    }
    request_stop();
    // Mark exited only once BOTH loops have finished (see writer_loop), so a
    // reader-only death still waits for the writer before this session is reaped.
    if (loops_finished_.fetch_add(1, std::memory_order_acq_rel) + 1U == 2U) {
        exited_.store(true, std::memory_order_release);
    }
}

// ----- TcpServer ------------------------------------------------------------

TcpServer::TcpServer(LocatorServerConfig config) : config_(std::move(config)) {
    latest_socket_speed_.store(
        std::numeric_limits<double>::quiet_NaN(),
        std::memory_order_relaxed
    );
}

TcpServer::~TcpServer() {
    stop();
}

void TcpServer::start() {
    if (running_.exchange(true, std::memory_order_acq_rel)) {
        return;
    }

    addrinfo hints{};
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_flags = AI_PASSIVE;

    addrinfo* resolved = nullptr;
    const auto port_str = std::to_string(config_.port);
    const auto gai = ::getaddrinfo(
        config_.host.c_str(),
        port_str.c_str(),
        &hints,
        &resolved
    );
    if (gai != 0 || resolved == nullptr) {
        running_.store(false, std::memory_order_release);
        throw std::runtime_error(
            "locator: getaddrinfo failed for " + config_.host + ":" + port_str
            + " (" + ::gai_strerror(gai) + ")"
        );
    }

    int fd = -1;
    for (addrinfo* candidate = resolved; candidate != nullptr; candidate = candidate->ai_next) {
        fd = ::socket(candidate->ai_family, candidate->ai_socktype, candidate->ai_protocol);
        if (fd < 0) {
            continue;
        }
        int yes = 1;
        (void)::setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
        if (::bind(fd, candidate->ai_addr, candidate->ai_addrlen) == 0) {
            break;
        }
        ::close(fd);
        fd = -1;
    }
    ::freeaddrinfo(resolved);

    if (fd < 0) {
        running_.store(false, std::memory_order_release);
        throw std::runtime_error(
            "locator: failed to bind " + config_.host + ":" + port_str
            + " (" + std::string(std::strerror(errno)) + ")"
        );
    }

    if (::listen(fd, 16) < 0) {
        ::close(fd);
        running_.store(false, std::memory_order_release);
        throw std::runtime_error(
            "locator: listen() failed (" + std::string(std::strerror(errno)) + ")"
        );
    }

    listen_fd_ = fd;
    acceptor_thread_ = std::thread([this]() { acceptor_loop(); });
}

void TcpServer::stop() {
    if (!running_.exchange(false, std::memory_order_acq_rel)) {
        return;
    }

    if (listen_fd_ >= 0) {
        (void)::shutdown(listen_fd_, SHUT_RDWR);
        (void)::close(listen_fd_);
        listen_fd_ = -1;
    }

    if (acceptor_thread_.joinable()) {
        acceptor_thread_.join();
    }

    std::vector<std::unique_ptr<ClientSession>> sessions;
    {
        std::lock_guard<std::mutex> guard(clients_mutex_);
        sessions = std::move(clients_);
        clients_.clear();
    }
    for (auto& session : sessions) {
        session->request_stop();
    }
    for (auto& session : sessions) {
        session->join();
    }
}

auto TcpServer::is_running() const -> bool {
    return running_.load(std::memory_order_acquire);
}

void TcpServer::publish(const ipc::ResultCollection& collection, const FilterParams& filter) {
    if (!running_.load(std::memory_order_acquire)) {
        return;
    }

    const auto observations = observations_from_collection(collection, filter);
    const auto payload_json = build_payload_json(observations, config_.protocol_version);
    auto packet = encode_packet(payload_json, config_.device_id);
    cache_latest_packet(packet);
    broadcast_packet(packet);
    // Reap exited sessions on the publish path too, so clients_ stays bounded
    // even when no new connections arrive to trigger an accept-time reap. Uses a
    // try-lock and joins outside the mutex, so publish() never blocks on it.
    try_reap_finished_clients();
}

auto TcpServer::latest_socket_speed() const -> std::optional<double> {
    // Read the timestamp first, then the value, mirroring the writer's order so a
    // value seen here is at least as fresh as its timestamp.
    const std::int64_t at_ns = latest_socket_speed_at_ns_.load(std::memory_order_acquire);
    const double value = latest_socket_speed_.load(std::memory_order_acquire);
    if (at_ns == 0 || std::isnan(value)) {
        return std::nullopt;
    }
    // Expire stale socket-fed speeds: a client that stopped sending (or
    // disconnected) must not pin a fixed speed indefinitely.
    const auto now_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()
    ).count();
    const auto stale_after_ns =
        std::chrono::duration_cast<std::chrono::nanoseconds>(kSocketSpeedStaleAfter).count();
    if (now_ns - at_ns > stale_after_ns) {
        return std::nullopt;
    }
    return value;
}

void TcpServer::acceptor_loop() {
    while (running_.load(std::memory_order_acquire)) {
        sockaddr_storage peer_addr{};
        socklen_t peer_len = sizeof(peer_addr);
        const int client_fd = ::accept(
            listen_fd_,
            reinterpret_cast<sockaddr*>(&peer_addr),
            &peer_len
        );
        if (client_fd < 0) {
            if (errno == EINTR || errno == ECONNABORTED) {
                continue;
            }
            if (errno == EMFILE || errno == ENFILE || errno == ENOBUFS || errno == ENOMEM) {
                // Transient resource exhaustion (often our own finished sessions
                // still holding fds): reap them, back off briefly, and keep
                // accepting. The acceptor must never die and silently stop serving.
                reap_finished_clients();
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
                continue;
            }
            // Shutdown closes the listening socket (EBADF/EINVAL) -> bail. But an
            // unexpected errno on a still-running server (e.g. EPERM from a firewall
            // rule) must NOT kill the acceptor and silently stop serving new clients:
            // log, back off, and keep accepting.
            if (!running_.load(std::memory_order_acquire)) {
                break;
            }
            std::cerr << "locator: accept() failed (errno=" << errno << "); retrying\n";
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            continue;
        }

        reap_finished_clients();

        apply_socket_keepalive(client_fd);
        auto session = std::make_unique<ClientSession>(
            client_fd,
            format_peer(peer_addr),
            config_.client_queue_size,
            config_.max_payload_bytes
        );
        const auto snapshot = latest_packet_copy();
        if (snapshot.has_value()) {
            session->enqueue(*snapshot);
        }
        session->start(latest_socket_speed_, latest_socket_speed_at_ns_);
        enroll_client(std::move(session));
    }
}

void TcpServer::enroll_client(std::unique_ptr<ClientSession> session) {
    std::lock_guard<std::mutex> guard(clients_mutex_);
    clients_.push_back(std::move(session));
}

void TcpServer::broadcast_packet(const std::vector<std::uint8_t>& packet) {
    std::lock_guard<std::mutex> guard(clients_mutex_);
    for (auto& client : clients_) {
        client->enqueue(packet);
    }
}

void TcpServer::reap_finished_clients() {
    std::vector<std::unique_ptr<ClientSession>> to_join;
    {
        std::lock_guard<std::mutex> guard(clients_mutex_);
        auto first_dead = std::partition(
            clients_.begin(),
            clients_.end(),
            [](const std::unique_ptr<ClientSession>& session) {
                return !session->has_exited();
            }
        );
        for (auto it = first_dead; it != clients_.end(); ++it) {
            to_join.push_back(std::move(*it));
        }
        clients_.erase(first_dead, clients_.end());
    }
    for (auto& session : to_join) {
        session->request_stop();
        session->join();
    }
}

void TcpServer::try_reap_finished_clients() {
    std::vector<std::unique_ptr<ClientSession>> to_join;
    {
        // try_to_lock: if the acceptor already holds the mutex (it reaps too),
        // skip this round rather than block the publish path.
        std::unique_lock<std::mutex> guard(clients_mutex_, std::try_to_lock);
        if (!guard.owns_lock()) {
            return;
        }
        auto first_dead = std::partition(
            clients_.begin(),
            clients_.end(),
            [](const std::unique_ptr<ClientSession>& session) {
                return !session->has_exited();
            }
        );
        for (auto it = first_dead; it != clients_.end(); ++it) {
            to_join.push_back(std::move(*it));
        }
        clients_.erase(first_dead, clients_.end());
    }
    // Join outside the lock: a finished session's threads are done, so join()
    // returns promptly without holding clients_mutex_.
    for (auto& session : to_join) {
        session->request_stop();
        session->join();
    }
}

void TcpServer::cache_latest_packet(std::vector<std::uint8_t> packet) {
    std::lock_guard<std::mutex> guard(latest_packet_mutex_);
    latest_packet_ = std::move(packet);
}

auto TcpServer::latest_packet_copy() const -> std::optional<std::vector<std::uint8_t>> {
    std::lock_guard<std::mutex> guard(latest_packet_mutex_);
    return latest_packet_;
}

}  // namespace radar::locator
