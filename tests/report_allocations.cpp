// Serialization-only allocation probe; runtime collection and file I/O are excluded.
#include "report/model.h"
#include <cstdio>
#include <cstdlib>
#include <new>
static size_t allocations, requested;
void* operator new(size_t size) {
    void* memory = std::malloc(size ? size : 1);
    if (!memory)
        throw std::bad_alloc();
    ++allocations;
    requested += size;
    return memory;
}
void* operator new[](size_t size) { return ::operator new(size); }
void operator delete(void* memory) noexcept { std::free(memory); }
void operator delete[](void* memory) noexcept { std::free(memory); }
void operator delete(void* memory, size_t) noexcept { std::free(memory); }
void operator delete[](void* memory, size_t) noexcept { std::free(memory); }
int main() {
    dumper::report::Declaration record;
    record.kind = "method";
    record.id = "method0";
    record.owner = "type0";
    record.name = "Unicode界面";
    record.type = "System.Boolean";
    const auto owner_key = dumper::report::Identity("", "type", "Fixture").key();
    record.owner_key = owner_key;
    record.type_state = "available";
    dumper::report::Identity identity(owner_key, "method", record.name);
    identity.add("System.String");
    identity.add("value");
    record.key = identity.key();
    record.count = 1;
    dumper::report::Parameter parameter;
    parameter.name = "parameter";
    parameter.type = "System.String";
    parameter.byref = false;
    record.parameters.push_back(parameter);
    for (int trial = 0; trial < 3; ++trial) {
        for (bool reuse : {false, true}) {
            allocations = requested = 0;
            size_t bytes = 0;
            dumper::report::Json buffer;
            for (int index = 0; index < 30000; ++index) {
                dumper::report::Json temporary;
                auto& json = reuse ? buffer : temporary;
                json.clear();
                if (!dumper::report::serialize(json, record))
                    return 1;
                bytes += json.view().size();
            }
            auto count = allocations, amount = requested;
            std::printf("trial=%d reuse=%d records=30000 bytes=%zu allocations=%zu requested=%zu\n",
                        trial, reuse, bytes, count, amount);
        }
    }
}
